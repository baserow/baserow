from django.db import transaction
from django.dispatch import receiver

from baserow.contrib.database.api.views.utils import serialize_public_view_info
from baserow.contrib.database.views import signals as view_signals
from baserow.contrib.database.views.registries import view_type_registry
from baserow.contrib.database.ws.public.rows.view_realtime_rows import (
    PublicViewRealtimeRowsType,
)
from baserow.contrib.database.ws.views.rows.registries import (
    view_realtime_rows_registry,
)
from baserow.ws.registries import page_registry


def _send_force_rows_refresh_if_view_public(view):
    if view.public:
        realtime_rows_type = view_realtime_rows_registry.get(
            PublicViewRealtimeRowsType.type
        )
        transaction.on_commit(
            lambda: realtime_rows_type.broadcast_force_rows_refresh(view)
        )


def _send_force_view_refresh_if_view_public(
    view,
):
    view_page_type = page_registry.get("view")
    view_type = view_type_registry.get_by_model(view.specific_class)

    if view.public and view_type.has_public_info:
        if not view_type.when_shared_publicly_requires_realtime_events:
            return

        def on_commit():
            view_page_type.broadcast(
                {
                    "type": "force_view_refresh",
                    "view_id": view.slug,
                    **serialize_public_view_info(view),
                },
                None,
                slug=view.slug,
            )

        transaction.on_commit(on_commit)


@receiver(view_signals.view_updated)
def public_view_updated(sender, view, user, **kwargs):
    _send_force_view_refresh_if_view_public(view)


@receiver(view_signals.view_filter_created)
def public_view_filter_created(sender, view_filter, user, **kwargs):
    _send_force_rows_refresh_if_view_public(view_filter.view)


@receiver(view_signals.view_filter_updated)
def public_view_filter_updated(sender, view_filter, user, **kwargs):
    _send_force_rows_refresh_if_view_public(view_filter.view)


@receiver(view_signals.view_filter_deleted)
def public_view_filter_deleted(sender, view_filter_id, view_filter, user, **kwargs):
    _send_force_rows_refresh_if_view_public(view_filter.view)


@receiver(view_signals.view_group_by_created)
def public_view_group_by_created(sender, view_group_by, user, **kwargs):
    _send_force_view_refresh_if_view_public(view_group_by.view)


@receiver(view_signals.view_group_by_updated)
def public_view_group_by_updated(sender, view_group_by, user, **kwargs):
    _send_force_view_refresh_if_view_public(view_group_by.view)


@receiver(view_signals.view_group_by_deleted)
def public_view_group_by_deleted(
    sender, view_group_by_id, view_group_by, user, **kwargs
):
    _send_force_view_refresh_if_view_public(view_group_by.view)


@receiver(view_signals.view_field_options_updated)
def public_view_field_options_updated(sender, view, user, **kwargs):
    _send_force_view_refresh_if_view_public(view)


@receiver(view_signals.view_configuration_changed)
def public_view_configuration_changed(sender, view, user, **kwargs):
    _send_force_view_refresh_if_view_public(view)
