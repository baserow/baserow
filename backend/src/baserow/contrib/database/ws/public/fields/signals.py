from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from django.db import transaction
from django.dispatch import receiver

from baserow.contrib.database.api.constants import PUBLIC_PLACEHOLDER_ENTITY_ID
from baserow.contrib.database.api.views.serializers import PublicFieldSerializer
from baserow.contrib.database.fields import signals as field_signals
from baserow.contrib.database.fields.models import Field, FormViewEditRowField
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.views import signals as view_signals
from baserow.contrib.database.views.models import FormView, View
from baserow.contrib.database.views.registries import view_type_registry
from baserow.contrib.database.ws.fields.signals import RealtimeFieldMessages
from baserow.contrib.database.ws.public.views.signals import (
    _send_force_view_refresh_if_view_public,
)
from baserow.core.cache import local_cache
from baserow.core.db import specific_iterator
from baserow.ws.registries import page_registry


def _broadcast_payload_to_views_with_restricted_related_fields(
    payload: Dict[str, Any],
    serialized_related_fields: List[Dict[str, Any]],
    views_with_hidden_fields: List[Tuple[View, Set[int]]],
):
    view_page_type = page_registry.get("view")
    serialized_related_fields = [
        f
        for f in serialized_related_fields
        if field_type_registry.get(
            f["type"]
        ).is_serialized_field_allowed_in_public_view(f)
    ]
    for view, hidden_fields in views_with_hidden_fields:
        payload["related_fields"] = [
            f for f in serialized_related_fields if f["id"] not in hidden_fields
        ]
        view_page_type.broadcast(
            payload,
            None,
            slug=view.slug,
        )


def _is_allowed_in_public_view(field: Field) -> bool:
    field = field.specific
    return field_type_registry.get_by_model(field).is_field_allowed_in_public_view(
        field
    )


def _send_payload_to_public_views_where_field_not_hidden(
    field: Field, payload: Dict[str, Any]
):
    related_fields = payload.pop("related_fields", [])
    related_field_ids = [f["id"] for f in related_fields]

    views_with_hidden_fields = _get_views_where_field_visible_and_hidden_fields_in_view(
        field,
        # Only bother calculating the hidden_fields set for the related_fields
        hidden_fields_field_ids_filter=related_field_ids,
    )
    _broadcast_payload_to_views_with_restricted_related_fields(
        payload, related_fields, views_with_hidden_fields
    )


def _get_public_views_with_hidden_fields(
    table_id: int,
    field_ids: Optional[List[int]] = None,
) -> List[Tuple[View, Set[int]]]:
    """
    Returns the public views for a table with their hidden field sets. Results
    are cached in the request-scoped local_cache so that repeated calls for the
    same table within a single request don't re-query.

    :param table_id: The id of the table to get the views for.
    :param field_ids: When provided, only calculate the hidden fields for these
        field ids, otherwise calculate for all fields in the table.
    :return: A list of (view, hidden_field_ids) tuples for all public views of the
    """

    def _fetch() -> List[Tuple[View, Set[int]]]:
        nonlocal field_ids

        views_qs = (
            View.objects.filter(public=True, table_id=table_id)
            .select_related("table__database__workspace")
            .prefetch_related("table__field_set")
        )

        specific_views = specific_iterator(
            views_qs,
            per_content_type_queryset_hook=(
                lambda model, queryset: view_type_registry.get_by_model(
                    model
                ).enhance_queryset(queryset)
            ),
        )
        if not specific_views:
            return []
        elif not field_ids:
            table = specific_views[0].table
            field_ids = [f.id for f in table.field_set.all()]

        result = []
        for view in specific_views:
            view = view.specific
            view_type = view_type_registry.get_by_model(view)
            if not view_type.when_shared_publicly_requires_realtime_events:
                continue

            hidden_field_ids = view_type.get_hidden_fields(view, field_ids)
            result.append((view, hidden_field_ids))

        return result

    return local_cache.get(
        f"public_views_with_hidden_fields_{table_id}_{field_ids}",
        default=_fetch,
    )


def _get_views_where_field_visible_and_hidden_fields_in_view(
    field: Field,
    hidden_fields_field_ids_filter: Optional[Iterable[int]] = None,
) -> List[Tuple[View, Set[int]]]:
    """
    Finds all public views where field is visible, along with the set of hidden
    field ids in each view.

    :param field: The field to check visibility for.
    :param hidden_fields_field_ids_filter: When provided, restricts hidden field
        calculation to just these field ids plus the field itself.
    :return: A list of (view, hidden_field_ids) tuples for views where field is
        visible.
    """

    if not _is_allowed_in_public_view(field):
        return []

    field_ids = (
        list({field.id, *hidden_fields_field_ids_filter})
        if hidden_fields_field_ids_filter
        else None
    )
    views_with_hidden = _get_public_views_with_hidden_fields(
        field.table_id, field_ids=field_ids
    )
    return [
        (view, hidden_field_ids)
        for view, hidden_field_ids in views_with_hidden
        if field.id not in hidden_field_ids
    ]


@receiver(field_signals.field_created)
def public_field_created(sender, field, related_fields, user, **kwargs):
    transaction.on_commit(
        lambda: _send_payload_to_public_views_where_field_not_hidden(
            field,
            RealtimeFieldMessages.field_created(
                field, related_fields, field_serializer_class=PublicFieldSerializer
            ),
        )
    )


@receiver(field_signals.field_restored)
def public_field_restored(sender, field, related_fields, user, **kwargs):
    transaction.on_commit(
        lambda: _send_payload_to_public_views_where_field_not_hidden(
            field,
            RealtimeFieldMessages.field_restored(
                field, related_fields, field_serializer_class=PublicFieldSerializer
            ),
        )
    )


@receiver(field_signals.field_updated)
def public_field_updated(sender, field, related_fields, user, old_field=None, **kwargs):
    was_public = _is_allowed_in_public_view(old_field or field)
    is_public = _is_allowed_in_public_view(field)

    if was_public and not is_public:
        # The field was changed into one public visitors must not see, so the
        # public views that showed it drop it.
        views = _get_views_where_field_visible_and_hidden_fields_in_view(old_field)

        def send_deleted():
            payload = RealtimeFieldMessages.field_deleted(
                PUBLIC_PLACEHOLDER_ENTITY_ID,
                field.id,
                related_fields,
                field_serializer_class=PublicFieldSerializer,
            )
            _broadcast_payload_to_views_with_restricted_related_fields(
                payload, payload.pop("related_fields", []), views
            )

        transaction.on_commit(send_deleted)
    elif is_public and not was_public:
        # Public visitors never received the field before it changed, and neither
        # its options in the view, so the views that show it load both again.
        for view, _ in _get_views_where_field_visible_and_hidden_fields_in_view(field):
            _send_force_view_refresh_if_view_public(view)
    else:
        transaction.on_commit(
            lambda: _send_payload_to_public_views_where_field_not_hidden(
                field,
                RealtimeFieldMessages.field_updated(
                    field, related_fields, field_serializer_class=PublicFieldSerializer
                ),
            )
        )


@receiver(field_signals.before_field_deleted)
def public_before_field_deleted(sender, field_id, field, user, **kwargs):
    # We have to check where the field is visible before it is deleted.
    return _get_views_where_field_visible_and_hidden_fields_in_view(
        field,
        # We don't know yet which fields will be related_fields so calculate the
        # hidden_fields set for all fields in the view as any could potentially be
        # a related_field.
        hidden_fields_field_ids_filter=None,
    )


@receiver(field_signals.field_deleted)
def public_field_deleted(
    sender, field_id, field, related_fields, user, before_return, **kwargs
):
    def send_deleted():
        views = dict(before_return)[public_before_field_deleted]
        payload = RealtimeFieldMessages.field_deleted(
            PUBLIC_PLACEHOLDER_ENTITY_ID,
            field_id,
            related_fields,
            field_serializer_class=PublicFieldSerializer,
        )
        serialized_related_fields = payload.pop("related_fields", [])

        _broadcast_payload_to_views_with_restricted_related_fields(
            payload, serialized_related_fields, views
        )

    transaction.on_commit(send_deleted)


@receiver(view_signals.view_updated)
def public_form_view_updated(sender, view, user, old_view=None, **kwargs):
    """
    An edit row field is only listed in a public view while its form is public
    and not trashed, so the public views that show such a field load their fields
    again when that changes.
    """

    if (
        issubclass(view.specific_class, FormView)
        and old_view is not None
        and old_view.public != view.public
    ):
        _refresh_public_views_showing_edit_row_fields_of(view)


@receiver(view_signals.view_deleted)
def public_form_view_deleted(sender, view_id, view, user, **kwargs):
    if issubclass(view.specific_class, FormView):
        _refresh_public_views_showing_edit_row_fields_of(view)


@receiver(view_signals.view_created)
def public_form_view_created(sender, view, user, **kwargs):
    # Also sent when the form is restored from the trash.
    if issubclass(view.specific_class, FormView):
        _refresh_public_views_showing_edit_row_fields_of(view)


def _refresh_public_views_showing_edit_row_fields_of(view: View):
    field_ids = list(
        FormViewEditRowField.objects.filter(
            form_view_id=view.id, allow_public_view_edit=True
        ).values_list("id", flat=True)
    )
    if not field_ids:
        return

    for public_view, hidden_field_ids in _get_public_views_with_hidden_fields(
        view.table_id, field_ids=field_ids
    ):
        if any(field_id not in hidden_field_ids for field_id in field_ids):
            _send_force_view_refresh_if_view_public(public_view)
