from copy import deepcopy
from decimal import MAX_PREC, Context, Decimal
from itertools import batched
from typing import List, Optional

from django.contrib.auth.models import AbstractUser
from django.core.cache import cache
from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from loguru import logger

from baserow.contrib.database.db.atomic import (
    read_committed_single_table_transaction,
)
from baserow.contrib.database.db.schema import safe_django_schema_editor
from baserow.contrib.database.fields.constants import DeleteFieldStrategyEnum
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.models import Database
from baserow.contrib.database.operations import CreateTableDatabaseTableOperationType
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.search.handler import SearchHandler
from baserow.contrib.database.table.models import Table
from baserow.contrib.database.table.operations import UpdateDatabaseTableOperationType
from baserow.contrib.database.table.signals import table_created, table_updated
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.view_types import GridViewType
from baserow.core.db import specific_queryset
from baserow.core.handler import CoreHandler
from baserow.core.utils import (
    ChildProgressBuilder,
    extract_allowed,
    remove_duplicates,
    set_allowed_attrs,
)

from .constants import (
    BASE_DATA_SYNC_ALLOWED_FIELDS,
    DATA_SYNC_JOB_STATE_DELETING_ROWS,
    DATA_SYNC_JOB_STATE_FETCHING_ROWS,
    DATA_SYNC_JOB_STATE_WRITING_ROWS,
    DATA_SYNC_ROWS_BATCH_SIZE,
)
from .exceptions import (
    DataSyncCredentialRequired,
    DataSyncDoesNotExist,
    PropertyNotFound,
    SyncDataSyncTableAlreadyRunning,
    SyncError,
    TwoWayDataSyncNotSupported,
    UniquePrimaryPropertyNotFound,
)
from .models import DataSync, DataSyncSyncedProperty
from .operations import SyncTableOperationType
from .registries import data_sync_type_registry, two_way_sync_strategy_type_registry
from .utils import SpooledRows, is_synced_field_read_only

LARGE_DATA_SYNC_SEARCH_UPDATE_MIN_CHANGED_ROWS = 10_000
LARGE_DATA_SYNC_SEARCH_UPDATE_THRESHOLD = 0.5


class DataSyncHandler:
    def _schedule_search_updates_after_sync(
        self,
        data_sync: DataSync,
        enabled_properties: List[DataSyncSyncedProperty],
        existing_row_count: int,
        changed_rows_count: int,
        row_ids_to_refresh: set[int],
        rows_deleted: bool,
    ) -> None:
        """
        :param data_sync: The data sync that was synced.
        :param enabled_properties: The properties whose fields were written.
        :param existing_row_count: How many rows the table had before the sync.
        :param changed_rows_count: How many rows were created, updated or deleted.
        :param row_ids_to_refresh: The ids of the created and updated rows. Only
            complete when no more than
            `LARGE_DATA_SYNC_SEARCH_UPDATE_MIN_CHANGED_ROWS` rows changed.
        :param rows_deleted: Whether rows were deleted.
        """

        if changed_rows_count == 0:
            return

        search_fields = [p.field for p in enabled_properties]
        full_field_search_update = (
            rows_deleted
            or changed_rows_count > LARGE_DATA_SYNC_SEARCH_UPDATE_MIN_CHANGED_ROWS
            or changed_rows_count
            >= existing_row_count * LARGE_DATA_SYNC_SEARCH_UPDATE_THRESHOLD
        )

        if full_field_search_update:
            SearchHandler.schedule_update_search_data(
                data_sync.table, fields=search_fields
            )
            return

        SearchHandler.schedule_update_search_data(
            data_sync.table,
            fields=search_fields,
            row_ids=sorted(row_ids_to_refresh),
        )

    def get_data_sync(
        self, data_sync_id: int, base_queryset: Optional[QuerySet] = None
    ) -> DataSync:
        """
        Returns the data sync matching the provided ID.

        :param data_sync_id: The data sync ID to fetch.
        :param base_queryset: Optionally change the default queryset.
        :return: The fetched data sync object.
        """

        if base_queryset is None:
            base_queryset = DataSync.objects

        try:
            return (
                base_queryset.select_related(
                    "table", "table__database", "table__database__workspace"
                )
                .prefetch_related("synced_properties")
                .get(pk=data_sync_id)
                .specific
            )
        except DataSync.DoesNotExist:
            raise DataSyncDoesNotExist(
                f"Data sync with ID {data_sync_id} does not exist."
            )

    def _get_two_way_sync_strategy_type(self, data_sync_type):
        strategy_type = data_sync_type.two_way_sync_strategy_type
        if not strategy_type:
            raise TwoWayDataSyncNotSupported(
                "Two-way sync is not supported for this data sync type."
            )
        return two_way_sync_strategy_type_registry.get(strategy_type)

    def create_data_sync_table(
        self,
        user: AbstractUser,
        database: Database,
        type_name: str,
        synced_properties: List[str],
        table_name: str,
        **kwargs: dict,
    ) -> DataSync:
        """
        Creates a new data sync, the related table, the synced fields, and will
        immediately sync the data.

        :param user: The user on whose behalf the data sync is created.
        :param database: The database where to create the synced table in.
        :param type_name: The type of the data sync that must be created.
        :param synced_properties: A list of data sync property keys that must be added.
            The primary unique ones are always added.
        :param table_name: The name of the synced table that will be created.
        :raises PropertyNotFound: When the `synced_properties` key is doesn't match a
            property.
        :raises UniquePrimaryPropertyNotFound: When no `unique_primary=True` property
            was returned by the data sync type.
        """

        CoreHandler().check_permissions(
            user,
            CreateTableDatabaseTableOperationType.type,
            workspace=database.workspace,
            context=database,
        )

        # Duplicates are not allowed because we can't have two of the same fields
        # that are synced.
        synced_properties = remove_duplicates(synced_properties)

        data_sync_type = data_sync_type_registry.get(type_name)
        model_class = data_sync_type.model_class

        allowed_fields = BASE_DATA_SYNC_ALLOWED_FIELDS + data_sync_type.allowed_fields
        values = extract_allowed(kwargs, allowed_fields)
        values = data_sync_type.prepare_values(user, values)

        # Check if there is two-way support if it must be enabled.
        if values.get("two_way_sync"):
            two_way_sync_strategy = self._get_two_way_sync_strategy_type(data_sync_type)
            two_way_sync_strategy.before_enable(database.workspace)

        # Create an empty table where we're going to sync the data into, and add it to
        # the values, so that it already can be used in the `get_properties` method.
        last_order = Table.get_last_order(database)
        table = Table.objects.create(
            database=database, order=last_order, name=table_name
        )
        values["table"] = table

        data_sync_instance = model_class(**values)
        data_sync_properties = data_sync_type.get_properties(data_sync_instance)

        # The unique primary properties must always be added to the table because
        # it's used for identification purposes.
        for data_sync_property in data_sync_properties:
            if (
                data_sync_property.unique_primary
                and data_sync_property.key not in synced_properties
            ):
                synced_properties.insert(0, data_sync_property.key)

        data_sync_instance.save()

        properties_to_create = []
        has_primary = False
        field_handler = FieldHandler()
        for index, synced_property in enumerate(synced_properties):
            data_sync_property = next(
                (p for p in data_sync_properties if p.key == synced_property), None
            )
            if not data_sync_property:
                raise PropertyNotFound(
                    synced_property,
                    f"The property {synced_property} is not found in "
                    f"{data_sync_type.type}.",
                )

            baserow_field = data_sync_property.to_baserow_field()
            baserow_field.name = field_handler.find_next_unused_field_name(
                table,
                [baserow_field.name],
            )
            baserow_field.order = index
            baserow_field.table = table
            baserow_field.read_only = is_synced_field_read_only(
                data_sync_property.unique_primary, values.get("two_way_sync")
            )
            baserow_field.immutable_type = True
            baserow_field.immutable_properties = data_sync_property.immutable_properties
            if data_sync_property.unique_primary and not has_primary:
                has_primary = True
                baserow_field.primary = True
            baserow_field.save()
            metadata = data_sync_property.get_metadata(baserow_field)

            properties_to_create.append(
                DataSyncSyncedProperty(
                    data_sync=data_sync_instance,
                    field=baserow_field,
                    key=synced_property,
                    unique_primary=data_sync_property.unique_primary,
                    metadata=metadata,
                )
            )

        if not has_primary:
            raise UniquePrimaryPropertyNotFound(
                "The data sync `data_sync_type.type` didn't return a unique_primary "
                "property."
            )

        DataSyncSyncedProperty.objects.bulk_create(properties_to_create)

        # Create default view.
        with translation.override(user.profile.language):
            ViewHandler().create_view(user, table, GridViewType.type, name=_("Grid"))

        # Create the table schema in the database.
        with safe_django_schema_editor() as schema_editor:
            # Django only creates indexes when the model is managed.
            model = table.get_model(managed=True)
            schema_editor.create_model(model)

        table_created.send(self, table=table, user=user)

        return data_sync_instance

    def update_data_sync_table(
        self,
        user: AbstractUser,
        data_sync: DataSync,
        synced_properties: List[str],
        **kwargs: dict,
    ) -> DataSync:
        """
        Updates the synced properties and data sync properties.

        :param user: The user on whose behalf the data sync is updated.
        :param data_sync: The data sync that must be updated.
        :param synced_properties: A list of all properties that must be in data sync
            table. New ones will be created, and removed ones will be deleted.
        :return: The updated data sync.
        """

        CoreHandler().check_permissions(
            user,
            UpdateDatabaseTableOperationType.type,
            workspace=data_sync.table.database.workspace,
            context=data_sync.table,
        )

        data_sync = data_sync.specific
        data_sync_type = data_sync_type_registry.get_by_model(data_sync)

        allowed_fields = BASE_DATA_SYNC_ALLOWED_FIELDS + data_sync_type.allowed_fields

        # Check if there is two-way support, if it must be enabled and wasn't enabled
        # before.
        if "two_way_sync" in kwargs and kwargs["two_way_sync"]:
            two_way_sync_strategy = self._get_two_way_sync_strategy_type(data_sync_type)
            two_way_sync_strategy.before_enable(data_sync.table.database.workspace)
            if not data_sync.two_way_sync:
                # If the two-way sync is enabled, but wasn't before, then reset the
                # number of consecutive failures because the user could have fixed the
                # problem after it was automatically disabled.
                data_sync.two_way_sync_consecutive_failures = 0

        for (
            secret_field,
            target_fields,
        ) in data_sync_type.secret_field_dependencies.items():
            target_changed = any(
                field in kwargs and kwargs[field] != getattr(data_sync, field)
                for field in target_fields
            )
            if target_changed and secret_field not in kwargs:
                raise DataSyncCredentialRequired(
                    "When changing the connection target, the credential must be "
                    "re-supplied."
                )

        synced_keys = DataSyncSyncedProperty.objects.filter(
            data_sync=data_sync
        ).values_list("key", flat=True)
        extends_sync = (
            bool(set(synced_properties) - set(synced_keys))
            or (
                bool(kwargs.get("auto_add_new_properties"))
                and not data_sync.auto_add_new_properties
            )
            or (bool(kwargs.get("two_way_sync")) and not data_sync.two_way_sync)
        )
        if (
            extends_sync
            and data_sync_type.extending_sync_requires_secrets
            and any(
                field not in kwargs
                for field in data_sync_type.secret_field_dependencies
            )
        ):
            raise DataSyncCredentialRequired(
                "When syncing more columns or turning on two-way sync, the "
                "credential must be re-supplied."
            )
        kwargs = data_sync_type.prepare_values(
            user, kwargs, instance=data_sync, extends_sync=extends_sync
        )

        data_sync = set_allowed_attrs(kwargs, allowed_fields, data_sync)
        data_sync.save()

        data_sync_properties = data_sync_type.get_properties(data_sync)
        data_sync_property_keys = [p.key for p in data_sync_properties]
        # Omit properties that are not available anymore to prevent the backend from
        # failing hard.
        synced_properties = [
            p for p in synced_properties if p in data_sync_property_keys
        ]

        self.set_data_sync_synced_properties(
            user,
            data_sync,
            synced_properties=synced_properties,
            data_sync_properties=data_sync_properties,
        )

        table_updated.send(
            self, table=data_sync.table, user=user, force_table_refresh=False
        )

        return data_sync

    def get_table_sync_lock_key(self, data_sync_id):
        return f"data_sync_{data_sync_id}_syncing_table"

    def sync_data_sync_table(
        self,
        user: AbstractUser,
        data_sync: DataSync,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> DataSync:
        """
        Synchronizes the table with the data sync. This will automatically create
        missing rows, update existing rows, and delete rows that no longer exist. There
        can only be one data sync active at the same time to avoid conflicts.

        :param user: The user on whose behalf the data sync is triggered.
        :param data_sync: The data sync object that must be synced.
        :param progress_builder: If provided will be used to build a child progress bar
            and report on this methods progress to the parent of the progress_builder.
        :raises SyncDataSyncTableAlreadyRunning: if the data sync table is already
            being synced. Only one can run concurrently.
        :return:
        """

        CoreHandler().check_permissions(
            user,
            SyncTableOperationType.type,
            workspace=data_sync.table.database.workspace,
            context=data_sync.table,
        )

        try:
            lock_key = self.get_table_sync_lock_key(data_sync.id)
            lock_acquired = cache.add(lock_key, "locked", timeout=2)

            if not lock_acquired:
                raise SyncDataSyncTableAlreadyRunning(
                    f"Sync data sync table of data sync {data_sync.id} is already"
                    f"running"
                )

            try:
                self._do_sync_table(user, data_sync, progress_builder)
            finally:
                cache.delete(lock_key)
        # If calling `get_all_rows` fails with a `SyncError`, then it's an expected
        # error, and it shouldn't fail hard. We do want to store the error in the
        # database to expose via the API.
        except SyncError as e:
            data_sync.last_error = str(e)
            data_sync.save(update_fields=("last_error",))
            return data_sync

        table_updated.send(
            self, table=data_sync.table, user=user, force_table_refresh=True
        )

        return data_sync

    def _do_sync_table(self, user, data_sync, progress_builder):
        progress = ChildProgressBuilder.build(progress_builder, 100)

        data_sync_type = data_sync_type_registry.get_by_model(data_sync)
        data_sync_type.before_sync_table(user, data_sync)
        data_sync_type.raise_if_not_connected(data_sync)
        all_properties = data_sync_type.get_properties(data_sync)
        key_to_property = {p.key: p for p in all_properties}
        progress.increment(by=1)  # makes the total `1`

        # Before doing anything we would need to run the
        # `set_data_sync_synced_properties` with the same visible properties. This is
        # because data sync type properties might have changed, and we want to make sure
        # they're in sync before syncing the rows.
        enabled_properties = DataSyncSyncedProperty.objects.filter(data_sync=data_sync)
        if data_sync.auto_add_new_properties:
            # If `auto_add_new_properties` is true, then we always want to enable all
            # the properties of the data sync. This automatically adds new ones.
            flat_enabled_properties = key_to_property
        else:
            flat_enabled_properties = [
                key
                for key in enabled_properties.values_list("key", flat=True)
                if key in key_to_property.keys()
            ]
        # Phase 1: schema. Brings the synced fields in line with the source and the
        # enabled properties: new ones are added, changed ones altered, obsolete
        # ones removed. It has to run first because `_fetch_and_write_rows` maps
        # the source values onto these fields and their select options, and the
        # source is fetched with the properties as they are after this step. It
        # commits on its own because `_fetch_and_write_rows` must not run inside a
        # transaction (see there), and an open ALTER TABLE would lock the table for
        # the whole fetch.
        #
        # Because this commits before the rows are written, a later failure can't
        # roll it back. That's fine: the schema is then already what the next
        # successful sync needs. An added column stays empty until that sync fills
        # it, and an altered or removed one would have ended up the same way once
        # a sync succeeded.
        with transaction.atomic():
            data_sync.two_way_sync = (
                DataSync.objects.select_for_update(no_key=True)
                .values_list("two_way_sync", flat=True)
                .get(id=data_sync.id)
            )
            self.set_data_sync_synced_properties(
                user,
                data_sync,
                synced_properties=flat_enabled_properties,
                data_sync_properties=all_properties,
            )
        progress.increment(by=1)  # makes the total `2`

        # Phase 2: fetch and write. Deliberately not wrapped in a transaction: the
        # fetch can take minutes, and an open transaction would hold the table and
        # field locks for that whole time, blocking users from editing rows and
        # fields while the sync waits on the source.
        self._fetch_and_write_rows(
            user,
            data_sync,
            data_sync_type,
            all_properties,
            progress,
        )

    @staticmethod
    def _get_current_model(data_sync: DataSync):
        """
        Returns the table model as the database has it right now. `get_model()`
        caches per thread, and a field added by a concurrent request during the
        fetch (for example through the settings API) is invalidated in that
        request's process, not in this one. The sync then queries a column the
        cached model doesn't know and fails, so the cache is bypassed here.
        """

        return data_sync.table.get_model(use_cache=False)

    @staticmethod
    def _fingerprint_row(row: dict, field_names: List[str]) -> int:
        """
        Reduces the given columns of a row to a single integer that changes
        whenever one of their values does, so the row can be compared against an
        earlier read without keeping the values themselves around. Trailing zeros
        of a number don't count, so raising a field's decimal places isn't an edit.
        """

        values = (row.get(name) for name in field_names)
        return hash(
            tuple(
                repr(
                    value.normalize(Context(prec=MAX_PREC))
                    if isinstance(value, Decimal)
                    else value
                )
                for value in values
            )
        )

    def _fetch_and_write_rows(
        self, user, data_sync, data_sync_type, all_properties, progress
    ):
        unique_primary_keys = [p.key for p in all_properties if p.unique_primary]

        # State of the rows that existed before any remote I/O started.
        #
        # The ids are used by the delete phase to tell a row the source dropped
        # apart from one a user created while the fetch was in flight.
        #
        # The unique keys are used by the create phase of a two-way sync for the
        # opposite case: a row a user deleted while the fetch was in flight. That
        # delete was pushed to the source, but the fetched data predates it, so
        # the row must not be created again from it.
        #
        # The fingerprint of each row's synced cells is used by the update phase to
        # detect rows a user changed *during* the fetch. Only the synced columns go
        # into it, so an edit to a column the sync doesn't own can't hold back a
        # change to one it does. Storing a fingerprint per row rather than the
        # values themselves keeps the memory footprint to one integer per row; the
        # write phase re-reads the current values under the table lock anyway.
        pre_fetch_field_names = []
        pre_fetch_fingerprints = {}
        pre_fetch_unique_keys = set()
        pre_fetch_row_ids = None
        if data_sync.two_way_sync:
            pre_fetch_model = self._get_current_model(data_sync)
            pre_fetch_key_to_field_name = {
                p.key: f"field_{p.field_id}"
                for p in DataSyncSyncedProperty.objects.filter(data_sync=data_sync)
            }
            pre_fetch_field_names = sorted(pre_fetch_key_to_field_name.values())
            for row in (
                pre_fetch_model.objects.all()
                .values("id", *pre_fetch_field_names)
                .iterator(chunk_size=DATA_SYNC_ROWS_BATCH_SIZE)
            ):
                pre_fetch_fingerprints[row["id"]] = self._fingerprint_row(
                    row, pre_fetch_field_names
                )
                pre_fetch_unique_keys.add(
                    tuple(
                        row[pre_fetch_key_to_field_name[key]]
                        for key in unique_primary_keys
                    )
                )
            pre_fetch_row_ids = set(pre_fetch_fingerprints.keys())
        # makes the total `3`
        progress.increment(by=1, state=DATA_SYNC_JOB_STATE_FETCHING_ROWS)

        # --- Fetch phase (outside transaction) ---
        # HTTP calls to external services (Jira, GitHub, etc.) happen here so that the
        # database transaction is not held open for the duration of potentially slow
        # network I/O. The rows are written to a temporary file while they arrive,
        # so that a large source isn't held in memory.
        with SpooledRows(
            data_sync_type.get_all_rows(
                data_sync,
                progress_builder=progress.create_child_builder(represents_progress=47),
            ),
            batch_size=DATA_SYNC_ROWS_BATCH_SIZE,
        ) as rows_of_data_sync:
            # Not every data sync type reports how far the fetch is.
            progress.set_progress(50, state=DATA_SYNC_JOB_STATE_WRITING_ROWS)
            self._write_rows(
                user,
                data_sync,
                data_sync_type,
                all_properties,
                rows_of_data_sync,
                pre_fetch_field_names,
                pre_fetch_fingerprints,
                pre_fetch_unique_keys,
                pre_fetch_row_ids,
                progress,
            )

    @staticmethod
    def _index_rows_by_unique_key(model, unique_key_field_names: List[str]):
        """
        Reads which row of the table belongs to which unique key of the source,
        without keeping the other values of the rows in memory.

        :param model: The model of the synced table.
        :param unique_key_field_names: The names of the fields holding the unique
            primary properties.
        :return: The row id per unique key, the ids of the rows without a key, and
            the ids of the rows whose key is already taken by an earlier row.
        """

        row_ids_by_key = {}
        keyless_row_ids = []
        copy_row_ids = []
        rows = (
            model.objects.all()
            .order_by("id")
            .values_list("id", *unique_key_field_names)
            .iterator(chunk_size=DATA_SYNC_ROWS_BATCH_SIZE)
        )
        for row_id, *row_key in rows:
            row_key = tuple(row_key)
            if None in row_key:
                keyless_row_ids.append(row_id)
            elif row_key in row_ids_by_key:
                copy_row_ids.append(row_id)
            else:
                row_ids_by_key[row_key] = row_id
        return row_ids_by_key, keyless_row_ids, copy_row_ids

    def _write_rows(
        self,
        user,
        data_sync,
        data_sync_type,
        all_properties,
        rows_of_data_sync,
        pre_fetch_field_names,
        pre_fetch_fingerprints,
        pre_fetch_unique_keys,
        pre_fetch_row_ids,
        progress,
    ):
        unique_primary_keys = [p.key for p in all_properties if p.unique_primary]
        # The keys the rows were actually fetched with, for the hook and the write
        # phase below.
        # An empty source has no rows to take the keys from, so every property
        # counts as fetched; there is nothing to look up in that case anyway.
        fetched_property_keys = rows_of_data_sync.property_keys or {
            p.key for p in all_properties
        }
        with transaction.atomic():
            data_sync_type.before_rows_written(
                user,
                data_sync,
                [p for p in all_properties if p.key in fetched_property_keys],
                rows_of_data_sync,
            )

        # --- Write phase (inside READ COMMITTED transaction) ---
        # Re-read schema and existing rows under the field/table lock so the diff is
        # computed against a schema that can't change underneath it.
        with read_committed_single_table_transaction(data_sync.table_id):
            # A sync whose write step overlaps this one waits here until it commits,
            # then reads the rows it wrote, so both can't add the same new row.
            DataSync.objects.select_for_update(no_key=True).get(id=data_sync.id)
            model = self._get_current_model(data_sync)
            key_to_property = {p.key: p for p in all_properties}
            # The enabled properties are read again because they can have changed
            # during the fetch. One enabled since then has no value in the fetched
            # rows of a source that only returns the enabled columns, and would
            # `KeyError` below; it's left alone here and filled by the next sync.
            # One that is no longer known to the source can't be written either.
            enabled_properties = [
                p
                for p in DataSyncSyncedProperty.objects.filter(data_sync=data_sync)
                if p.key in fetched_property_keys and p.key in key_to_property
            ]
            key_to_field_id = {p.key: f"field_{p.field_id}" for p in enabled_properties}
            progress.increment(by=1)  # makes the total `51`

            # A field removed during the fetch can't be read anymore, and a
            # fingerprint over a different set of columns would flag every row as
            # edited. The comparison is only made when the columns are unchanged.
            model_field_names = {
                f"field_{field_id}" for field_id in model._field_objects.keys()
            }
            fingerprint_field_names = [
                name for name in pre_fetch_field_names if name in model_field_names
            ]
            fingerprints_comparable = fingerprint_field_names == pre_fetch_field_names
            existing_row_field_names = {
                "id",
                *key_to_field_id.values(),
                *fingerprint_field_names,
            }

            # Only the id of every existing row is kept. Its values are read when
            # the batch holding its source row is compared, so that the memory used
            # doesn't grow with the size of the rows.
            row_ids_by_key, keyless_row_ids, copy_row_ids = (
                self._index_rows_by_unique_key(
                    model, [key_to_field_id[key] for key in unique_primary_keys]
                )
            )
            existing_row_count = (
                len(row_ids_by_key) + len(keyless_row_ids) + len(copy_row_ids)
            )
            progress.increment(by=4)  # makes the total `55`

            changed_rows_count = 0
            row_ids_to_refresh = set()
            write_progress = progress.create_child(
                represents_progress=40, total=len(rows_of_data_sync)
            )
            for batch in rows_of_data_sync.batches():
                batch_keys = [
                    tuple(row[key] for key in unique_primary_keys) for row in batch
                ]
                existing_rows = {
                    row["id"]: row
                    for row in model.objects.filter(
                        id__in=[
                            row_ids_by_key[row_key]
                            for row_key in batch_keys
                            if row_ids_by_key.get(row_key) is not None
                        ]
                    ).values(*existing_row_field_names)
                }

                rows_to_create = []
                rows_to_update = []
                for row_key, new_record_data in zip(batch_keys, batch):
                    row_id = row_ids_by_key.get(row_key)
                    # A key that is set to `None` was already synced by an earlier
                    # row of the source, which then returned the key twice. What is
                    # still set to a row id in the end, is not in the source.
                    if row_key in row_ids_by_key and row_id is None:
                        continue
                    row_ids_by_key[row_key] = None

                    existing_record = existing_rows.get(row_id)
                    if existing_record is None:
                        # A row that existed when the fetch started but is gone now
                        # was deleted by a user in the meantime. For a two-way sync
                        # that delete has already been pushed to the source, so the
                        # fetched copy is stale and creating it again would undo
                        # the user's delete. The next sync reads the source after
                        # the push and settles it. A one-way synced table is
                        # read-only, so a missing row there is always one the
                        # source has to bring back.
                        if data_sync.two_way_sync and row_key in pre_fetch_unique_keys:
                            logger.warning(
                                f"Data sync {data_sync.id} skipped creating a row in "
                                f"table {data_sync.table_id} because it was deleted "
                                f"in Baserow while the source was being read. The "
                                f"next sync will settle it."
                            )
                            continue
                        rows_to_create.append(
                            {
                                f"field_{property.field_id}": new_record_data[
                                    property.key
                                ]
                                for property in enabled_properties
                            }
                        )
                        continue

                    # A row whose synced cells moved since the fetch started was
                    # edited while the source was being read, so the values in
                    # hand predate that edit. For a two-way sync the edit has
                    # already been pushed to the source, which means writing the
                    # fetched values would overwrite current state with an older
                    # read of the same source. The row is left alone; the next
                    # sync reads the source after the push and settles it. Rows
                    # created during the fetch have no fingerprint and are
                    # written normally.
                    pre_fetch_fingerprint = pre_fetch_fingerprints.get(row_id)
                    if (
                        fingerprints_comparable
                        and pre_fetch_fingerprint is not None
                        and self._fingerprint_row(
                            existing_record, fingerprint_field_names
                        )
                        != pre_fetch_fingerprint
                    ):
                        logger.warning(
                            f"Data sync {data_sync.id} skipped updating row {row_id} "
                            f"in table {data_sync.table_id} because one of its "
                            f"synced cells changed in Baserow while the source was "
                            f"being read. The next sync will settle it."
                        )
                        continue
                    # Only the cells that moved are written. The rows are not
                    # locked between this read and the write, so a cell a user
                    # edits in that window survives as long as the sync doesn't
                    # touch it. A cell the source changed too is overwritten; see
                    # https://github.com/baserow/baserow/issues/6113.
                    changed_values = {}
                    for enabled_property in enabled_properties:
                        key = enabled_property.key
                        value = new_record_data[key]
                        field_name = key_to_field_id[key]
                        baserow_row_value = existing_record[field_name]
                        data_sync_property = key_to_property[key]
                        if data_sync_property.is_equal(baserow_row_value, value):
                            continue

                        changed_values[field_name] = value
                    if changed_values:
                        rows_to_update.append({"id": row_id, **changed_values})

                if len(rows_to_create) > 0:
                    created_rows = RowHandler().create_rows(
                        user=user,
                        table=data_sync.table,
                        model=model,
                        rows_values=rows_to_create,
                        generate_error_report=False,
                        send_realtime_update=False,
                        send_webhook_events=False,
                        skip_search_update=True,
                        signal_params={"skip_two_way_sync": True},
                    )
                    changed_rows_count += len(created_rows.created_rows)
                    row_ids_to_refresh.update(
                        row.id for row in created_rows.created_rows
                    )
                    if created_rows.cascade_update:
                        row_ids_to_refresh.update(created_rows.cascade_update.row_ids)

                if len(rows_to_update) > 0:
                    updated_rows = RowHandler().update_rows(
                        user=user,
                        table=data_sync.table,
                        rows_values=rows_to_update,
                        model=model,
                        send_realtime_update=False,
                        send_webhook_events=False,
                        skip_search_update=True,
                        signal_params={"skip_two_way_sync": True},
                    )
                    changed_rows_count += len(updated_rows.updated_rows)
                    row_ids_to_refresh.update(
                        row.id for row in updated_rows.updated_rows
                    )
                    if updated_rows.cascade_update:
                        row_ids_to_refresh.update(updated_rows.cascade_update.row_ids)

                if changed_rows_count > LARGE_DATA_SYNC_SEARCH_UPDATE_MIN_CHANGED_ROWS:
                    # The search data of every row is then updated, so the ids
                    # don't have to be kept.
                    row_ids_to_refresh.clear()
                write_progress.increment(by=len(batch))

            # makes the total `95`
            progress.set_progress(95, state=DATA_SYNC_JOB_STATE_DELETING_ROWS)

            row_ids_to_delete = []
            if data_sync.delete_unmatched_rows:
                row_ids_to_delete = [
                    row_id for row_id in row_ids_by_key.values() if row_id is not None
                ] + keyless_row_ids
                # Rows that did not exist when the fetch started can't be missing
                # from the source; they were created by a user in the meantime.
                if pre_fetch_row_ids is not None:
                    row_ids_to_delete = [
                        row_id
                        for row_id in row_ids_to_delete
                        if row_id in pre_fetch_row_ids
                    ]

            for row_ids in batched(row_ids_to_delete, DATA_SYNC_ROWS_BATCH_SIZE):
                RowHandler().delete_rows(
                    user=user,
                    table=data_sync.table,
                    row_ids=list(row_ids),
                    model=model,
                    send_realtime_update=False,
                    send_webhook_events=False,
                    permanently_delete=True,
                    signal_params={"skip_two_way_sync": True},
                )
            if len(copy_row_ids) > 0:
                copy_row_ids = list(
                    model.objects.filter(id__in=copy_row_ids)
                    .select_for_update()
                    .values_list("id", flat=True)
                )
            if len(copy_row_ids) > 0:
                RowHandler().delete_rows(
                    user=user,
                    table=data_sync.table,
                    row_ids=copy_row_ids,
                    model=model,
                    send_realtime_update=False,
                    send_webhook_events=False,
                    signal_params={"skip_two_way_sync": True},
                )
            progress.increment(by=5)  # makes the total `100`

            self._schedule_search_updates_after_sync(
                data_sync=data_sync,
                enabled_properties=enabled_properties,
                existing_row_count=existing_row_count,
                changed_rows_count=changed_rows_count + len(row_ids_to_delete),
                row_ids_to_refresh=row_ids_to_refresh,
                rows_deleted=len(row_ids_to_delete) > 0,
            )

            # Recorded in the same transaction as the rows, so the two can't come
            # apart: a worker killed right after the commit leaves a data sync
            # that knows it synced, and one killed before it leaves neither.
            data_sync.last_sync = timezone.now()
            data_sync.last_error = None
            data_sync.save(update_fields=("last_sync", "last_error"))

    def set_data_sync_synced_properties(
        self,
        user: Optional[AbstractUser],
        data_sync: DataSync,
        synced_properties: List[str],
        data_sync_properties: Optional[List[DataSyncSyncedProperty]] = None,
    ):
        """
        Changes the properties that are visible in the synced table. If a visible
        property is removed from the list, then it will be removed from the table. If
        a new property is added, the field will be created.

        :param user: The user on whose behalf the properties are updated.
        :param data_sync: The data sync of which the properties must be updated.
        :param synced_properties: A list of all properties that must be in data sync
            table. New ones will be created, and removed ones will be deleted.
        :param data_sync_properties: If the data sync properties have already been
            fetched, they can be provided as argument to avoid fetching them again.
        """

        # Remove the web_socket_id, so that the client receives the real-time messages
        # when a field is created or deleted. These fields are not exposed to the user
        # when making the API call, so this informs the user about those changes.
        user = deepcopy(user)
        user.web_socket_id = None

        # No need to do a permission check because that's handled in the FieldHandler
        # create and delete methods.

        # Duplicates are not allowed because we can't have two of the same fields
        # that are synced.
        synced_properties = remove_duplicates(synced_properties)
        data_sync_type = data_sync_type_registry.get_by_model(data_sync)

        # If the `data_sync_properties` have been provided, then it's because they've
        # already been fetched, and there is no need to do that for a second time.
        if data_sync_properties is None:
            data_sync_properties = data_sync_type.get_properties(data_sync)

        for data_sync_property in data_sync_properties:
            if (
                data_sync_property.unique_primary
                and data_sync_property.key not in synced_properties
            ):
                synced_properties.insert(0, data_sync_property.key)

        enabled_properties = DataSyncSyncedProperty.objects.filter(
            data_sync=data_sync,
        ).prefetch_related(
            # Deliberately using the trashed fields. They still synced because the
            # user has the ability to restore them.
            Prefetch(
                "field", queryset=specific_queryset(Field.objects_and_trash.all())
            ),
            "field__select_options",
        )
        enabled_properties_per_key = {p.key: p for p in enabled_properties}
        enabled_property_keys = enabled_properties_per_key.keys()
        properties_to_be_removed = []
        properties_to_be_updated = []
        properties_to_be_added = []

        for synced_property in synced_properties:
            data_sync_property = next(
                (p for p in data_sync_properties if p.key == synced_property), None
            )
            if not data_sync_property:
                raise PropertyNotFound(
                    f"The property {synced_property} is not found in "
                    f"{data_sync_type.type}."
                )
            if synced_property not in enabled_property_keys:
                properties_to_be_added.append(data_sync_property)
            elif synced_property in enabled_property_keys:
                enabled_property = enabled_properties_per_key[synced_property]
                existing_field_class = enabled_property.field.specific_class
                new_field = data_sync_property.to_baserow_field()

                existing_metadata = enabled_property.metadata
                new_metadata = data_sync_property.get_metadata(
                    enabled_property.field, existing_metadata
                )

                # If the field type, immutable_properties or unique_primary has changed,
                # then the field must be updated.
                if (
                    not isinstance(new_field, existing_field_class)
                    or data_sync_property.immutable_properties
                    != enabled_property.field.immutable_properties
                    or is_synced_field_read_only(
                        data_sync_property.unique_primary, data_sync.two_way_sync
                    )
                    != enabled_property.field.read_only
                    or data_sync_property.unique_primary
                    != enabled_property.unique_primary
                    # If the metadata has changed, then the field must be updated
                    # because the metadata is updated there. This is for example used
                    # in the local Baserow data sync to map the select option cell
                    # values.
                    or existing_metadata != new_metadata
                ):
                    properties_to_be_updated.append((data_sync_property, new_metadata))

        for enabled_property in enabled_properties:
            if enabled_property.key not in synced_properties:
                properties_to_be_removed.append(enabled_property)

        handler = FieldHandler()

        # The stored flag can be stale (a renamed primary key, a copy made without
        # it), so the source decides which field becomes primary.
        unique_primary_keys = {p.key for p in data_sync_properties if p.unique_primary}
        unique_primary_field = next(
            (ep.field for ep in enabled_properties if ep.key in unique_primary_keys),
            None,
        )

        for data_sync_property_instance in properties_to_be_removed:
            field = data_sync_property_instance.field
            # If we're about to delete the primary field, first move primary to the
            # unique_primary field so the table is never left without one.
            if (
                field.primary
                and unique_primary_field
                and unique_primary_field.id != field.id
            ):
                handler.change_primary_field(
                    user=user,
                    table=data_sync.table,
                    new_primary_field=unique_primary_field,
                )
            data_sync_property_instance.delete()
            handler.delete_field(
                user=user,
                field=field,
                allow_deleting_primary=True,
                delete_strategy=DeleteFieldStrategyEnum.PERMANENTLY_DELETE,
            )

        has_primary = data_sync.table.field_set.filter(primary=True).exists()

        for data_sync_property in properties_to_be_added:
            baserow_field = data_sync_property.to_baserow_field()
            baserow_field_type = field_type_registry.get_by_model(baserow_field)
            field_kwargs = baserow_field.__dict__
            field_kwargs["read_only"] = is_synced_field_read_only(
                data_sync_property.unique_primary, data_sync.two_way_sync
            )
            field_kwargs["immutable_type"] = True
            field_kwargs["immutable_properties"] = (
                data_sync_property.immutable_properties
            )
            if data_sync_property.unique_primary and not has_primary:
                has_primary = True
                field_kwargs["primary"] = True
            # It could be that a field with the same name already exists. In that case,
            # we don't want to block the creation of the field, but rather find a name
            # that works.
            new_name = handler.find_next_unused_field_name(
                data_sync.table,
                [field_kwargs.pop("name")],
            )
            field = handler.create_field(
                user=user,
                table=data_sync.table,
                type_name=baserow_field_type.type,
                name=new_name,
                **field_kwargs,
            )
            metadata = data_sync_property.get_metadata(field)
            DataSyncSyncedProperty.objects.create(
                data_sync=data_sync,
                field=field,
                key=data_sync_property.key,
                unique_primary=data_sync_property.unique_primary,
                metadata=metadata,
            )

        for data_sync_property, new_metadata in properties_to_be_updated:
            enabled_property = enabled_properties_per_key[data_sync_property.key]
            baserow_field = data_sync_property.to_baserow_field()
            baserow_field_type = field_type_registry.get_by_model(baserow_field)
            field_kwargs = baserow_field.__dict__
            field_kwargs["read_only"] = is_synced_field_read_only(
                data_sync_property.unique_primary, data_sync.two_way_sync
            )
            field_kwargs["immutable_type"] = True
            field_kwargs["immutable_properties"] = (
                data_sync_property.immutable_properties
            )
            if field_kwargs["name"] != enabled_property.field.name:
                field_kwargs["name"] = handler.find_next_unused_field_name(
                    data_sync.table,
                    [field_kwargs["name"]],
                    field_ids_to_ignore=[enabled_property.field.id],
                )
            enabled_property.field = handler.update_field(
                user=user,
                field=enabled_property.field.specific,
                new_type_name=baserow_field_type.type,
                **field_kwargs,
            )
            enabled_property.unique_primary = data_sync_property.unique_primary
            enabled_property.metadata = new_metadata
            enabled_property.save(
                update_fields=(
                    "unique_primary",
                    "metadata",
                )
            )
