from copy import deepcopy
from typing import List

from django.db.models import Q

from baserow.contrib.database.api.constants import PUBLIC_PLACEHOLDER_ENTITY_ID
from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.table.cache import table_model_local_key
from baserow.contrib.database.views.models import View
from baserow.contrib.database.ws.views.rows.registries import ViewRealtimeRowsType
from baserow.core.cache import local_cache
from baserow.ws.registries import page_registry


def _get_db_columns_not_allowed_in_public_views(table_id: int) -> List[str]:
    def _fetch():
        # Joins the content types instead of using their cached ids, so it's
        # always one query, even before Django has cached them.
        content_types = Q()
        for field_type in field_type_registry.get_all():
            if not field_type.can_expose_row_values_in_public_view:
                meta = field_type.model_class._meta
                content_types |= Q(
                    content_type__app_label=meta.app_label,
                    content_type__model=meta.model_name,
                )
        if not content_types:
            return []
        field_ids = Field.objects.filter(content_types, table_id=table_id).order_by()
        return [f"field_{i}" for i in field_ids.values_list("id", flat=True)]

    # Under the table model's key, so that a field change clears it.
    return local_cache.get(
        f"{table_model_local_key(table_id)}_not_public_db_columns", default=_fetch
    )


class PublicViewRealtimeRowsType(ViewRealtimeRowsType):
    type = "public_view"

    def get_views_filter(self) -> Q:
        return Q(public=True)

    def broadcast(self, view, payload, user=None):
        view_page_type = page_registry.get("view")
        payload = deepcopy(payload)
        payload["table_id"] = PUBLIC_PLACEHOLDER_ENTITY_ID
        # The rows are serialized with every field the view shows, including
        # those that must never reach an anonymous visitor, whatever their
        # field option says.
        db_columns = _get_db_columns_not_allowed_in_public_views(view.table_id)
        for key in ("rows", "rows_before_update"):
            for row in payload.get(key) or []:
                for db_column in db_columns:
                    row.pop(db_column, None)
        view_page_type.broadcast(
            payload,
            slug=view.slug,
        )

    def broadcast_force_rows_refresh(self, view: View) -> None:
        view_page_type = page_registry.get("view")
        view_page_type.broadcast(
            {"type": "force_view_rows_refresh", "view_id": view.slug},
            None,
            slug=view.slug,
        )
