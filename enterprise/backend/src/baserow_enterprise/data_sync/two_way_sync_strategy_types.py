from collections.abc import Iterator
from contextlib import contextmanager

from django.conf import settings
from django.db import transaction

from celery.exceptions import SoftTimeLimitExceeded

from baserow.contrib.database.data_sync.exceptions import (
    SyncError,
    UnconfirmedWriteError,
    UnreadableDataSyncSecret,
)
from baserow.contrib.database.data_sync.models import DataSync
from baserow.contrib.database.data_sync.registries import (
    TwoWaySyncStrategy,
    data_sync_type_registry,
)
from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.fields.signals import field_updated
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.cache import invalidate_table_in_model_cache
from baserow.contrib.database.table.signals import table_updated
from baserow.core.db import specific_iterator
from baserow_enterprise.features import DATA_SYNC
from baserow_premium.license.handler import LicenseHandler

from .models import DEACTIVATION_REASON_FAILURE, DEACTIVATION_REASON_LICENSE_UNAVAILABLE
from .notification_types import (
    TwoWaySyncDeactivatedNotificationType,
    TwoWaySyncUpdateFailedNotificationType,
)


@contextmanager
def _time_limit_as_unconfirmed_write() -> Iterator[None]:
    """
    Gives a push that runs out of time the same retries and notifications as any
    other failed push.

    :raises UnconfirmedWriteError: When the task reaches its soft time limit.
    """

    try:
        yield
    except SoftTimeLimitExceeded as exc:
        raise UnconfirmedWriteError(
            "The data source did not confirm the change in time."
        ) from exc


class RealtimePushTwoWaySyncStrategy(TwoWaySyncStrategy):
    """
    Two-way data sync strategy that pushes the changes made in the synced table
    directly to the data sync source. It's a simple implementation that just uses the
    data sync type to create everything is real-time.

    The changes made in the source table must be synced in periodically or manually.
    This strategy is perfect for systems where you can write to, but not receive
    real-time events. Because the source table will always be up to date, there will
    be no conflicts.

    That last point holds except while a sync's fetch is in flight: the rows it read
    predate any edit made after it started reading, even though that edit has already
    been pushed to the source. The sync therefore compares each row's synced cells
    against their pre-fetch state and declines to update the rows that moved in the
    meantime, leaving them to the next sync, which reads the source after the push.
    Only two-way syncs are affected; one-way synced fields are read-only, so a user
    cannot edit them at all.
    """

    type = "realtime_push"

    def before_enable(self, workspace):
        LicenseHandler.raise_if_workspace_doesnt_have_feature(DATA_SYNC, workspace)

    def deactivate_two_way_sync(self, data_sync, deactivation_reason):
        with transaction.atomic():
            data_sync = (
                DataSync.objects.filter(pk=data_sync.id, two_way_sync=True)
                .select_for_update(no_key=True)
                .first()
            )
            if not data_sync:
                return

            data_sync.two_way_sync = False
            data_sync.save()
            # Change all the fields to read only because it should not be
            # possible to change the cell value after the two-way sync is
            # disabled.
            fields = list(
                specific_iterator(
                    Field.objects.filter(
                        datasyncsyncedproperty__data_sync=data_sync, read_only=False
                    )
                )
            )
            Field.objects_and_trash.filter(
                datasyncsyncedproperty__data_sync=data_sync, read_only=False
            ).update(read_only=True)
            invalidate_table_in_model_cache(data_sync.table_id)
            TwoWaySyncDeactivatedNotificationType.notify_admins_in_workspace(
                data_sync, deactivation_reason
            )
            for field in fields:
                field.read_only = True
                field_updated.send(self, field=field, related_fields=[], user=None)
            table_updated.send(
                self, table=data_sync.table, user=None, force_table_refresh=False
            )

    def _can_push(self, data_sync):
        if not data_sync.two_way_sync:
            return False
        if LicenseHandler.workspace_has_feature(
            DATA_SYNC, data_sync.table.database.workspace
        ):
            return True
        self.deactivate_two_way_sync(data_sync, DEACTIVATION_REASON_LICENSE_UNAVAILABLE)
        return False

    def retry_of_fail_with_notification(self, sync_error, task_context, data_sync):
        if task_context.request.retries >= settings.BASEROW_TWO_WAY_SYNC_MAX_RETRIES:
            self.fail_with_notification(sync_error, data_sync)
        else:
            # Retries the task with an exponential backoff.
            task_context.retry(countdown=2**task_context.request.retries)

    def fail_with_notification(self, sync_error, data_sync):
        TwoWaySyncUpdateFailedNotificationType.notify_admins_in_workspace(
            data_sync, str(sync_error)
        )

        # It works again once the encryption key is back.
        if isinstance(sync_error, UnreadableDataSyncSecret):
            return

        data_sync.two_way_sync_consecutive_failures += 1
        data_sync.save(update_fields=["two_way_sync_consecutive_failures"])

        # If the update failed 8 consecutive times, excluding the retries,
        # then there is a problem with the two-way data sync, and we want to
        # disable it.
        if (
            data_sync.two_way_sync_consecutive_failures
            >= settings.BASEROW_TWO_WAY_SYNC_MAX_CONSECUTIVE_FAILURES
        ):
            self.deactivate_two_way_sync(data_sync, DEACTIVATION_REASON_FAILURE)

    def reset_failures_if_needed(self, data_sync):
        if data_sync.two_way_sync_consecutive_failures > 0:
            data_sync.two_way_sync_consecutive_failures = 0
            data_sync.save(update_fields=["two_way_sync_consecutive_failures"])

    def rows_created(self, task_context, serialized_rows, data_sync):
        if not self._can_push(data_sync):
            return

        data_sync_type = data_sync_type_registry.get_by_model(data_sync.specific_class)

        try:
            # This creates the row in the data sync source using the protocol of the
            # data sync type. Note that the returned list can contain a list of changes
            # that must be applied in the Baserow table. This can be the case when the
            # unique ID is managed by the data source.
            with _time_limit_as_unconfirmed_write():
                rows_to_update = data_sync_type.create_rows(serialized_rows, data_sync)
        except UnconfirmedWriteError as sync_error:
            # The source may have added the rows already, so a retry could add them
            # twice.
            return self.fail_with_notification(sync_error, data_sync)
        except SyncError as sync_error:
            return self.retry_of_fail_with_notification(
                sync_error, task_context, data_sync
            )

        self.reset_failures_if_needed(data_sync)

        if rows_to_update is None:
            return

        rows_to_update = [
            row
            for row in rows_to_update
            # Filter out the objects that don't contain any updates.
            if row and not (len(row) == 1 and "id" in row)
        ]

        if len(rows_to_update) == 0:
            return

        # When creating a row, it's possible that the unique primary value was
        # generated. If the data sync returns a list of dict rows, it means that some
        # values must be updated.
        with transaction.atomic():
            RowHandler().force_update_rows(
                user=None,
                table=data_sync.table,
                rows_values=rows_to_update,
                signal_params={"skip_two_way_sync": True},
            )

    def rows_updated(self, task_context, serialized_rows, data_sync, updated_field_ids):
        if not self._can_push(data_sync):
            return

        data_sync_type = data_sync_type_registry.get_by_model(data_sync.specific_class)

        try:
            with _time_limit_as_unconfirmed_write():
                data_sync_type.update_rows(
                    serialized_rows, data_sync, updated_field_ids
                )
        except SyncError as sync_error:
            return self.retry_of_fail_with_notification(
                sync_error, task_context, data_sync
            )

        self.reset_failures_if_needed(data_sync)

    def rows_deleted(self, task_context, serialized_rows, data_sync):
        if not self._can_push(data_sync):
            return

        data_sync_type = data_sync_type_registry.get_by_model(data_sync.specific_class)

        try:
            with _time_limit_as_unconfirmed_write():
                data_sync_type.delete_rows(serialized_rows, data_sync)
        except SyncError as sync_error:
            return self.retry_of_fail_with_notification(
                sync_error, task_context, data_sync
            )

        self.reset_failures_if_needed(data_sync)
