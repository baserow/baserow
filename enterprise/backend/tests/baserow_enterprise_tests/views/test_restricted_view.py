import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import ANY, call, patch

from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from pytest_unordered import unordered
from starlette.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.database.action.scopes import TableActionScopeType
from baserow.contrib.database.api.constants import PUBLIC_PLACEHOLDER_ENTITY_ID
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import DateField
from baserow.contrib.database.rows.actions import (
    CreateRowActionType,
    CreateRowsActionType,
    DeleteRowActionType,
    DeleteRowsActionType,
    MoveRowActionType,
    UpdateRowActionType,
    UpdateRowsActionType,
)
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.tokens.handler import TokenHandler
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.models import (
    GalleryViewFieldOptions,
    GridView,
    GridViewFieldOptions,
    View,
    ViewDecoration,
    ViewGroupBy,
    ViewSort,
)
from baserow.contrib.database.views.registries import view_type_registry
from baserow.contrib.database.views.view_ownership_types import (
    CollaborativeViewOwnershipType,
)
from baserow.contrib.database.views.view_types import GalleryViewType, GridViewType
from baserow.contrib.database.ws.views.rows.handler import ViewRealtimeRowsHandler
from baserow.core.action.handler import ActionHandler
from baserow.core.action.registries import action_type_registry
from baserow.core.exceptions import PermissionDenied as BaserowPermissionDenied
from baserow.core.utils import get_value_at_path
from baserow.test_utils.helpers import assert_undo_redo_actions_are_valid
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role
from baserow_enterprise.view_ownership_types import RestrictedViewOwnershipType
from baserow_enterprise.ws.restricted_view.fields.signals import (
    _broadcast_payload_to_all_restricted_views,
)
from baserow_premium.row_comments.handler import (
    RowCommentHandler,
    RowCommentsNotificationModes,
)
from baserow_premium.views.models import (
    CalendarViewFieldOptions,
    KanbanViewFieldOptions,
    TimelineViewFieldOptions,
)
from baserow_premium.views.view_types import (
    CalendarViewType,
    KanbanViewType,
    TimelineViewType,
)


@pytest.mark.django_db
def test_get_public_views_which_include_row(
    enterprise_data_fixture, django_assert_num_queries
):
    """
    One test to check if the restricted view is included in the
    `get_filtered_views_where_row_is_visible` is enough because we already have
    plenty of tests related to the public view, which reuses the same code, in
    `tests/baserow/contrib/database/view/test_view_handler.py`
    """

    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table)
    restricted_view = enterprise_data_fixture.create_grid_view(
        user, table=table, order=0, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_grid_view(
        user,
        table=table,
        order=0,
    )
    # Should not appear in any results
    enterprise_data_fixture.create_form_view(
        user, table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_grid_view(user, table=table)

    # Public View 1 has filters which match row 1
    enterprise_data_fixture.create_view_filter(
        view=restricted_view, field=visible_field, type="equal", value="Visible"
    )

    row = RowHandler().create_row(
        user=user,
        table=table,
        values={
            f"field_{visible_field.id}": "Visible",
        },
    )
    row2 = RowHandler().create_row(
        user=user,
        table=table,
        values={
            f"field_{visible_field.id}": "Not Visible",
        },
    )

    model = table.get_model()
    checker = ViewRealtimeRowsHandler().get_views_row_checker(
        table, model, only_include_views_which_want_realtime_events=True
    )
    assert checker.get_filtered_views_where_row_is_visible(row) == [
        restricted_view,
    ]
    assert checker.get_filtered_views_where_row_is_visible(row2) == []


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_when_row_created_restricted_views_receive_restricted_row_ws_event(
    mock_broadcast_to_channel_group,
    enterprise_data_fixture,
):
    """
    One test to check if correct payload is broadcasted is enough because we already
    have plenty of tests related to the public view, which reuses the same code, in
    `tests/baserow/contrib/database/ws/public/test_public_ws_rows_signals.py`
    """

    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table)
    # Only restricted event should be sent to this view.
    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table,
        ownership_type=RestrictedViewOwnershipType.type,
        public=False,
    )
    # Both public and restricted event should be sent to this view.
    public_and_restricted_view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type, public=True
    )
    # No event should be sent to this view.
    enterprise_data_fixture.create_form_view(
        table=table,
        ownership_type=RestrictedViewOwnershipType.type,
        public=True,
    )
    enterprise_data_fixture.create_form_view(
        table=table,
        ownership_type=CollaborativeViewOwnershipType.type,
        public=False,
    )

    row = RowHandler().create_row(
        user=user,
        table=table,
        values={
            f"field_{visible_field.id}": "Visible",
        },
    )

    assert list(mock_broadcast_to_channel_group.delay.mock_calls) == unordered(
        [
            call(f"table-{table.id}", ANY, ANY, None),
            call(
                f"restricted-view-{restricted_view.id}",
                {
                    "type": "rows_created",
                    "table_id": table.id,
                    "rows": [
                        {
                            "id": row.id,
                            "order": "1.00000000000000000000",
                            f"field_{visible_field.id}": "Visible",
                        }
                    ],
                    "metadata": {},
                    "before_row_id": None,
                },
                None,
                None,
            ),
            call(
                f"view-{public_and_restricted_view.slug}",
                {
                    "type": "rows_created",
                    "table_id": PUBLIC_PLACEHOLDER_ENTITY_ID,
                    "rows": [
                        {
                            "id": row.id,
                            "order": "1.00000000000000000000",
                            f"field_{visible_field.id}": "Visible",
                        }
                    ],
                    "metadata": {},
                    "before_row_id": None,
                },
                None,
                None,
            ),
            call(
                f"restricted-view-{public_and_restricted_view.id}",
                {
                    "type": "rows_created",
                    "table_id": table.id,
                    "rows": [
                        {
                            "id": row.id,
                            "order": "1.00000000000000000000",
                            f"field_{visible_field.id}": "Visible",
                        }
                    ],
                    "metadata": {},
                    "before_row_id": None,
                },
                None,
                None,
            ),
        ]
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_filters_are_visible_for_builders_and_up(enterprise_data_fixture, api_client):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    table = enterprise_data_fixture.create_database_table(user=user)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=restricted_view, type="equal", field=text_field
    )
    enterprise_data_fixture.create_view_filter_group(view=restricted_view)

    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=filters",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert len(response_json)
    assert len(response_json[0]["filters"]) == 1
    assert len(response_json[0]["filter_groups"]) == 1


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_filters_are_invisible_for_editors_and_down(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=restricted_view, type="equal", field=text_field
    )
    enterprise_data_fixture.create_view_filter_group(view=restricted_view)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=restricted_view.id),
    )

    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=filters",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert len(response_json)
    assert len(response_json[0]["filters"]) == 0
    assert len(response_json[0]["filter_groups"]) == 0

    row = RowHandler().create_row(user, table, {text_field.db_column: "Row"})
    link_field = FieldHandler().create_field(
        user, table, "link_row", name="Link", link_row_table=table
    )

    def list_views():
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get(
                reverse("api:database:views:list", kwargs={"table_id": table.id})
                + "?include=filters",
                HTTP_AUTHORIZATION=f"JWT {token2}",
            )
        assert response.json()[0]["filters"] == []
        return len(captured)

    queries_without_link_filter = list_views()
    enterprise_data_fixture.create_view_filter(
        view=restricted_view, type="link_row_has", field=link_field, value=str(row.id)
    )
    assert list_views() == queries_without_link_filter


view_type_url_mapping = {
    GridViewType.type: ("api:database:views:grid:list", "create_grid_view", "results"),
    GalleryViewType.type: (
        "api:database:views:gallery:list",
        "create_gallery_view",
        "results",
    ),
    KanbanViewType.type: (
        "api:database:views:kanban:list",
        "create_kanban_view",
        "rows.null.results",
    ),
    CalendarViewType.type: (
        "api:database:views:calendar:list",
        "create_calendar_view",
        "rows.2021-01-01.results",
    ),
    TimelineViewType.type: (
        "api:database:views:timeline:list",
        "create_timeline_view",
        "results",
    ),
}


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_filters_are_not_forcefully_applied_to_all_views_types_for_builders_and_up(
    enterprise_data_fixture, premium_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    table = enterprise_data_fixture.create_database_table(user=user)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    RowHandler().create_row(user, table, values={f"field_{text_field.id}": "a"})
    RowHandler().create_row(user, table, values={f"field_{text_field.id}": "b"})

    for view_type in view_type_registry.get_all():
        if not view_type.can_filter:
            continue

        if view_type.type not in view_type_url_mapping:
            assert False, f"{view_type.type} must be added to `view_type_url_mapping`"

        view_path, fixture_create, response_path = view_type_url_mapping[view_type.type]

        view = getattr(premium_data_fixture, fixture_create)(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )
        enterprise_data_fixture.create_view_filter(
            view=view, type="equal", value="a", field=text_field
        )

        for field in table.field_set.all():
            if field.specific_class == DateField:
                table.get_model().objects.all().update(
                    **{f"field_{field.id}": datetime(2021, 1, 1)}
                )

        # Adding a filter to the query params should enable the adhoc filtering,
        # if the user is builder or higher, which results in not applying the
        # original view filters. We therefore expect both row_1 and row_2 in the
        # response.
        query_param = (
            '?filters={"filter_type":"AND","filters":['
            '{"type":"not_equal","field":' + str(text_field.id) + ',"value":"c"}'
            '],"groups":[]}'
            "&from_timestamp=2021-01-01"
            "&to_timestamp=2021-02-01"
        )
        response = api_client.get(
            reverse(view_path, kwargs={"view_id": view.id}) + query_param,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        # We expect both row_1 and row_2 when applying the query params.
        assert len(get_value_at_path(response_json, response_path)) == 2, view_type.type


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_filters_are_forcefully_applied_to_all_views_types_for_editors_and_down(
    enterprise_data_fixture,
    premium_data_fixture,
    api_client,
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )

    RowHandler().create_row(user, table, values={f"field_{text_field.id}": "a"})
    RowHandler().create_row(user, table, values={f"field_{text_field.id}": "b"})

    for view_type in view_type_registry.get_all():
        if not view_type.can_filter:
            continue

        if view_type.type not in view_type_url_mapping:
            assert False, f"{view_type.type} must be added to `view_type_url_mapping`"

        view_path, fixture_create, response_path = view_type_url_mapping[view_type.type]

        view = getattr(premium_data_fixture, fixture_create)(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )
        enterprise_data_fixture.create_view_filter(
            view=view, type="equal", value="a", field=text_field
        )
        _set_field_option(view, text_field, hidden=False)

        RoleAssignmentHandler().assign_role(
            user2,
            workspace,
            role=editor_role,
            scope=View.objects.get(id=view.id),
        )

        for field in table.field_set.all():
            if field.specific_class == DateField:
                table.get_model().objects.all().update(
                    **{f"field_{field.id}": datetime(2021, 1, 1)}
                )

        # Adding a filter to the query params should not enable the adhoc filtering,
        # if the user is editor or lower, so the view filters are forcefully applied.
        # We therefore expect only row_1 in the response.
        query_param = (
            '?filters={"filter_type":"AND","filters":['
            '{"type":"not_equal","field":' + str(text_field.id) + ',"value":"c"}'
            '],"groups":[]}'
            "&from_timestamp=2021-01-01"
            "&to_timestamp=2021-02-01"
        )
        response = api_client.get(
            reverse(view_path, kwargs={"view_id": view.id}) + query_param,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token2}",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        # We expect only row_1 to be in there because user2 only has editor permissions
        # to the view and should therefore not be able to see row 2 because it does not
        # match the filters of the view.
        assert len(get_value_at_path(response_json, response_path)) == 1, view_type.type


def _set_field_option(view, field, hidden):
    model_map = {
        "gridviewfieldoptions_set": (GridViewFieldOptions, "grid_view"),
        "galleryviewfieldoptions_set": (GalleryViewFieldOptions, "gallery_view"),
        "kanbanviewfieldoptions_set": (KanbanViewFieldOptions, "kanban_view"),
        "calendarviewfieldoptions_set": (CalendarViewFieldOptions, "calendar_view"),
        "timelineviewfieldoptions_set": (TimelineViewFieldOptions, "timeline_view"),
    }
    for attr, (model_cls, fk_name) in model_map.items():
        if hasattr(view, attr):
            model_cls.objects.update_or_create(
                **{fk_name: view, "field": field}, defaults={"hidden": hidden}
            )
            return

    raise ValueError(f"Unsupported view type: {type(view)}")


def _set_field_hidden(view, hidden_field, visible_fields=None):
    _set_field_option(view, hidden_field, hidden=True)
    for f in visible_fields or []:
        _set_field_option(view, f, hidden=False)


# Maps view type to (url_name, fixture method name, response_path). Kanban and
# Calendar are tested separately because they need extra setup (single_select field
# and date field respectively).
hidden_field_view_type_url_mapping = {
    GridViewType.type: (
        "api:database:views:grid:list",
        "create_grid_view",
        "results",
    ),
    GalleryViewType.type: (
        "api:database:views:gallery:list",
        "create_gallery_view",
        "results",
    ),
    TimelineViewType.type: (
        "api:database:views:timeline:list",
        "create_timeline_view",
        "results",
    ),
}


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_fields_visible_for_builders_and_up(
    enterprise_data_fixture, premium_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
        },
    )

    for view_type_str, (
        view_path,
        fixture_create,
        response_path,
    ) in hidden_field_view_type_url_mapping.items():
        view = getattr(premium_data_fixture, fixture_create)(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )

        _set_field_hidden(view, hidden_field, visible_fields=[visible_field])

        response = api_client.get(
            reverse(view_path, kwargs={"view_id": view.id}) + "?include=field_options",
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK, view_type_str
        response_json = response.json()
        rows = get_value_at_path(response_json, response_path)
        assert f"field_{hidden_field.id}" in rows[0], (
            f"Builder should see hidden field in {view_type_str}"
        )
        assert str(hidden_field.id) in response_json.get("field_options", {}), (
            f"Builder should see hidden field options in {view_type_str}"
        )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_fields_excluded_for_editors_and_down(
    enterprise_data_fixture, premium_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
        },
    )

    for view_type_str, (
        view_path,
        fixture_create,
        response_path,
    ) in hidden_field_view_type_url_mapping.items():
        view = getattr(premium_data_fixture, fixture_create)(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )

        # Hide the field in this view.
        _set_field_hidden(view, hidden_field, visible_fields=[visible_field])

        RoleAssignmentHandler().assign_role(
            user2,
            workspace,
            role=editor_role,
            scope=View.objects.get(id=view.id),
        )

        response = api_client.get(
            reverse(view_path, kwargs={"view_id": view.id}) + "?include=field_options",
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token2}",
        )
        assert response.status_code == HTTP_200_OK, view_type_str
        response_json = response.json()
        rows = get_value_at_path(response_json, response_path)
        # Editor should NOT see the hidden field value.
        assert f"field_{hidden_field.id}" not in rows[0], (
            f"Editor should not see hidden field in {view_type_str}"
        )
        # Editor should see the visible field.
        assert f"field_{visible_field.id}" in rows[0], (
            f"Editor should see visible field in {view_type_str}"
        )
        field_options = response_json.get("field_options", {})
        assert str(hidden_field.id) not in field_options, (
            f"Editor should not see hidden field options in {view_type_str}"
        )
        assert str(visible_field.id) in field_options, (
            f"Editor should see visible field options in {view_type_str}"
        )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_cannot_create_row_with_hidden_field_values(
    enterprise_data_fixture,
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    user2 = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    with pytest.raises(BaserowPermissionDenied):
        RowHandler().create_row(
            user2,
            table,
            values={f"field_{hidden_field.id}": "sneaky"},
            view=view,
        )

    # Editor can create a row with only visible field values.
    row = RowHandler().create_row(
        user2,
        table,
        values={f"field_{visible_field.id}": "ok"},
        view=view,
    )
    assert row is not None


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_cannot_update_row_with_hidden_field_values(
    enterprise_data_fixture,
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    user2 = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    row = RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor tries to update hidden field value via view — should fail.
    with pytest.raises(BaserowPermissionDenied):
        RowHandler().update_row(
            user2,
            table,
            row,
            values={f"field_{hidden_field.id}": "sneaky"},
            view=view,
        )

    # Editor can update visible field values.
    updated_row = RowHandler().update_row(
        user2,
        table,
        row,
        values={f"field_{visible_field.id}": "updated"},
        view=view,
    )
    assert getattr(updated_row, f"field_{visible_field.id}") == "updated"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_can_move_row_in_restricted_view(enterprise_data_fixture):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    user2 = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    enterprise_data_fixture.create_text_field(table=table, primary=True)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )

    row_1 = RowHandler().create_row(user, table)
    row_2 = RowHandler().create_row(user, table)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Without the view the editor only has the role on the view scope, so the
    # table-level move permission is denied.
    with pytest.raises(BaserowPermissionDenied):
        RowHandler().move_row_by_id(user2, table, row_2.id, before_row=row_1)

    # With the view the editor is allowed to move the row, just like updating it.
    moved_row = RowHandler().move_row_by_id(
        user2, table, row_2.id, before_row=row_1, view=view
    )
    assert moved_row.order < row_1.order


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_can_move_row_in_restricted_view_via_api(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    enterprise_data_fixture.create_text_field(table=table, primary=True)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )

    row_1 = RowHandler().create_row(user, table)
    row_2 = RowHandler().create_row(user, table)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    move_url = reverse(
        "api:database:rows:move",
        kwargs={"table_id": table.id, "row_id": row_2.id},
    )

    # Without the view query param the editor only has the role on the view scope,
    # so the table-level move permission is denied.
    response = api_client.patch(
        f"{move_url}?before_id={row_1.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED

    # Providing the view allows the editor to move the row.
    response = api_client.patch(
        f"{move_url}?before_id={row_1.id}&view={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK

    row_2.refresh_from_db()
    row_1.refresh_from_db()
    assert row_2.order < row_1.order


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_can_undo_redo_move_row_in_restricted_view(enterprise_data_fixture):
    enterprise_data_fixture.enable_enterprise()

    session_id = "session-id"
    user = enterprise_data_fixture.create_user()
    user2 = enterprise_data_fixture.create_user(session_id=session_id)
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    enterprise_data_fixture.create_text_field(table=table, primary=True)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )

    row_1 = RowHandler().create_row(user, table)
    row_2 = RowHandler().create_row(user, table)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    assert row_1.order < row_2.order

    action_type_registry.get_by_type(MoveRowActionType).do(
        user2, table, row_2.id, before_row=row_1, view=view
    )

    row_1.refresh_from_db()
    row_2.refresh_from_db()
    assert row_2.order < row_1.order

    actions_undone = ActionHandler.undo(
        user2, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert_undo_redo_actions_are_valid(actions_undone, [MoveRowActionType])

    row_1.refresh_from_db()
    row_2.refresh_from_db()
    assert row_1.order < row_2.order

    actions_redone = ActionHandler.redo(
        user2, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert_undo_redo_actions_are_valid(actions_redone, [MoveRowActionType])

    row_1.refresh_from_db()
    row_2.refresh_from_db()
    assert row_2.order < row_1.order


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_cannot_create_row_with_hidden_field_values_user_field_names(
    enterprise_data_fixture,
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    user2 = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(
        table=table, primary=True, name="Visible"
    )
    hidden_field = enterprise_data_fixture.create_text_field(table=table, name="Hidden")

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor tries to create a row setting a hidden field via user_field_names — should
    # fail.
    with pytest.raises(BaserowPermissionDenied):
        RowHandler().create_row(
            user2,
            table,
            values={"Hidden": "sneaky"},
            view=view,
            user_field_names=True,
        )

    # Editor can create a row with only visible field values using user_field_names.
    row = RowHandler().create_row(
        user2,
        table,
        values={"Visible": "ok"},
        view=view,
        user_field_names=True,
    )
    assert row is not None


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_fetching_restricted_view_fields(
    enterprise_data_fixture,
    api_client,
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table, primary=False)

    grid = enterprise_data_fixture.create_grid_view(
        table=table,
        user=user,
        create_options=False,
        ownership_type=RestrictedViewOwnershipType.type,
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, visible_field, hidden=False
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, hidden_field, hidden=True
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=editor_role, scope=View.objects.get(pk=grid.id)
    )

    # Without view param, editor has no table-level field access.
    url = reverse("api:database:fields:list", kwargs={"table_id": table.id})
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED

    # With view param, editor sees only visible fields.
    response = api_client.get(
        url + f"?view={grid.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert len(response_json) == 1
    assert response_json[0]["id"] == visible_field.id


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_fetching_restricted_view_fields_as_admin(
    enterprise_data_fixture,
    api_client,
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table, primary=False)

    grid = enterprise_data_fixture.create_grid_view(
        table=table,
        user=user,
        create_options=False,
        ownership_type=RestrictedViewOwnershipType.type,
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, visible_field, hidden=False
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, hidden_field, hidden=True
    )

    admin_role = Role.objects.get(uid="ADMIN")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(user2, workspace, role=admin_role, scope=table)

    # Admin sees all fields even hidden ones.
    url = reverse("api:database:fields:list", kwargs={"table_id": table.id})
    response = api_client.get(
        url + f"?view={grid.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert len(response_json) == 2


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_fetching_restricted_view_fields_view_does_not_belong_to_table(
    enterprise_data_fixture,
    api_client,
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    table2 = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    grid = enterprise_data_fixture.create_grid_view(
        table=table2,
        user=user,
        create_options=False,
        ownership_type=RestrictedViewOwnershipType.type,
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, visible_field, hidden=False
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=editor_role, scope=View.objects.get(pk=grid.id)
    )

    # View belongs to a different table — should return 404.
    url = reverse("api:database:fields:list", kwargs={"table_id": table.id})
    response = api_client.get(
        url + f"?view={grid.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response_json["error"] == "ERROR_VIEW_DOES_NOT_EXIST"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_fields_excluded_for_kanban_view_editor(
    enterprise_data_fixture, premium_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
        },
    )

    view = premium_data_fixture.create_kanban_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    _set_field_hidden(view, hidden_field, visible_fields=[visible_field])

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    response = api_client.get(
        reverse("api:database:views:kanban:list", kwargs={"view_id": view.id})
        + "?include=field_options",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()

    # Kanban groups rows under select option keys. Check any group's first row.
    for key, group in response_json.get("rows", {}).items():
        for row in group.get("results", []):
            assert f"field_{hidden_field.id}" not in row, (
                "Editor should not see hidden field in kanban row"
            )
            assert f"field_{visible_field.id}" in row, (
                "Editor should see visible field in kanban row"
            )

    field_options = response_json.get("field_options", {})
    assert str(hidden_field.id) not in field_options, (
        "Editor should not see hidden field options in kanban"
    )
    assert str(visible_field.id) in field_options, (
        "Editor should see visible field options in kanban"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_fields_excluded_for_calendar_view_editor(
    enterprise_data_fixture, premium_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = premium_data_fixture.create_calendar_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    _set_field_hidden(view, hidden_field, visible_fields=[visible_field])

    # Fill date field so the calendar has rows in the queried range.
    date_field = view.date_field
    model = table.get_model()
    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
            f"field_{date_field.id}": "2021-01-15",
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    response = api_client.get(
        reverse("api:database:views:calendar:list", kwargs={"view_id": view.id})
        + "?include=field_options&from_timestamp=2021-01-01&to_timestamp=2021-02-01",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()

    # Calendar groups rows by date. Check each group's rows.
    for key, group in response_json.get("rows", {}).items():
        for row in group.get("results", []):
            assert f"field_{hidden_field.id}" not in row, (
                "Editor should not see hidden field in calendar row"
            )
            assert f"field_{visible_field.id}" in row, (
                "Editor should see visible field in calendar row"
            )

    field_options = response_json.get("field_options", {})
    assert str(hidden_field.id) not in field_options, (
        "Editor should not see hidden field options in calendar"
    )
    assert str(visible_field.id) in field_options, (
        "Editor should see visible field options in calendar"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_grid_view_filter_endpoint_excludes_hidden_fields(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    row = RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "secret",
        },
    )

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # The POST filter endpoint fetches specific rows/fields.
    response = api_client.post(
        reverse("api:database:views:grid:list", kwargs={"view_id": view.id}),
        {"row_ids": [row.id], "field_ids": [visible_field.id, hidden_field.id]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert len(response_json) == 1
    assert f"field_{hidden_field.id}" not in response_json[0]
    assert f"field_{visible_field.id}" in response_json[0]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_grid_view_filter_endpoint_excludes_rows_outside_the_view_filters(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    name_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    status_field = enterprise_data_fixture.create_text_field(table=table)
    visible, outside = (
        RowHandler().create_row(
            user,
            table,
            values={
                f"field_{name_field.id}": status,
                f"field_{status_field.id}": status,
            },
        )
        for status in ("visible", "secret")
    )

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=view, field=status_field, type="equal", value="visible"
    )
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=Role.objects.get(uid="NO_ACCESS"), scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=Role.objects.get(uid="VIEWER"),
        scope=View.objects.get(id=view.id),
    )

    def list_row_ids(jwt, **body):
        response = api_client.post(
            reverse("api:database:views:grid:list", kwargs={"view_id": view.id}),
            {"row_ids": [visible.id, outside.id], **body},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {jwt}",
        )
        assert response.status_code == HTTP_200_OK
        return [row["id"] for row in response.json()]

    assert list_row_ids(token2) == [visible.id]
    # The filtered field doesn't have to be one of the requested fields.
    assert list_row_ids(token2, field_ids=[name_field.id]) == [visible.id]
    # A builder can change the filters, so they are not enforced.
    assert list_row_ids(token) == [visible.id, outside.id]


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role_uid", ["VIEWER", "COMMENTER"])
def test_hidden_fields_excluded_from_field_listing_for_all_lower_roles(
    enterprise_data_fixture, api_client, role_uid
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    grid = enterprise_data_fixture.create_grid_view(
        table=table,
        user=user,
        create_options=False,
        ownership_type=RestrictedViewOwnershipType.type,
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, visible_field, hidden=False
    )
    enterprise_data_fixture.create_grid_view_field_option(
        grid, hidden_field, hidden=True
    )

    role = Role.objects.get(uid=role_uid)
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=role, scope=View.objects.get(pk=grid.id)
    )

    url = reverse("api:database:fields:list", kwargs={"table_id": table.id})
    response = api_client.get(
        url + f"?view={grid.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    field_ids = {f["id"] for f in response.json()}
    assert visible_field.id in field_ids
    assert hidden_field.id not in field_ids


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_field_row_values_not_leaked_in_grid_view(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "public",
            f"field_{hidden_field.id}": "secret",
        },
    )
    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "public2",
            f"field_{hidden_field.id}": "secret2",
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    response = api_client.get(
        reverse("api:database:views:grid:list", kwargs={"view_id": view.id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    rows = response.json()["results"]
    assert len(rows) == 2
    for row in rows:
        assert f"field_{hidden_field.id}" not in row, (
            "Hidden field value must not appear in row response"
        )
        assert "secret" not in str(row), (
            "Hidden field value must not leak anywhere in the row"
        )
        assert f"field_{visible_field.id}" in row


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_hidden_field_aggregation_excluded_for_editor(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_number_field(table=table)
    hidden_field = enterprise_data_fixture.create_number_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view,
        field=hidden_field,
        defaults={
            "hidden": True,
            "aggregation_type": "sum",
            "aggregation_raw_type": "sum",
        },
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view,
        field=visible_field,
        defaults={
            "hidden": False,
            "aggregation_type": "sum",
            "aggregation_raw_type": "sum",
        },
    )

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": 10,
            f"field_{hidden_field.id}": 99,
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    response = api_client.get(
        reverse(
            "api:database:views:grid:field-aggregations",
            kwargs={"view_id": view.id},
        ),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    # Visible field aggregation should be present.
    assert f"field_{visible_field.id}" in response_json
    # Hidden field aggregation must not leak.
    assert f"field_{hidden_field.id}" not in response_json

    ViewGroupBy.objects.create(view=view, field=hidden_field, order="ASC")
    url = reverse(
        "api:database:views:grid:field-aggregations", kwargs={"view_id": view.id}
    )
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token2}")
    assert response.status_code == HTTP_200_OK
    assert f"field_{visible_field.id}" in response.json()
    assert f"field_{hidden_field.id}" not in response.json()

    response = api_client.get(
        url,
        {f"filter__field_{hidden_field.id}__equal": "99"},
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_FILTER_FIELD_NOT_FOUND"

    response = api_client.get(
        reverse("api:database:views:grid:group-by-data", kwargs={"view_id": view.id}),
        {"group_by": f"field_{visible_field.id}", "include_totals": "true"},
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    body = response.json()
    assert body["aggregations"] == {f"field_{visible_field.id}": 10}
    assert [group["aggregations"] for group in body["pages"][0]["groups"]] == [
        {f"field_{visible_field.id}": 10}
    ]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_search_does_not_match_hidden_fields_for_editor(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "public",
            f"field_{hidden_field.id}": "uniquesecret",
        },
    )

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor searches for a value only present in the hidden field.
    response = api_client.get(
        reverse("api:database:views:grid:list", kwargs={"view_id": view.id})
        + "?search=uniquesecret",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["count"] == 0, (
        "Editor should not find rows by hidden field value"
    )

    # Admin can still find the row by searching the hidden field value.
    response = api_client.get(
        reverse("api:database:views:grid:list", kwargs={"view_id": view.id})
        + "?search=uniquesecret",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["count"] == 1, "Admin should find rows by hidden field value"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_sorts_on_hidden_fields_excluded_for_editor(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    # Create sorts: one on hidden field, one on visible field.
    ViewSort.objects.create(view=view, field=hidden_field, order=0)
    ViewSort.objects.create(view=view, field=visible_field, order=1)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor lists views with sortings included.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=sortings",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    sort_fields = [s["field"] for s in target_view["sortings"]]
    assert hidden_field.id not in sort_fields, (
        "Editor should not see sort on hidden field"
    )
    assert visible_field.id in sort_fields, "Editor should see sort on visible field"

    # Admin sees all sorts.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=sortings",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    sort_fields = [s["field"] for s in target_view["sortings"]]
    assert hidden_field.id in sort_fields, "Admin should see sort on hidden field"
    assert visible_field.id in sort_fields, "Admin should see sort on visible field"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_group_bys_on_hidden_fields_excluded_for_editor(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    # Create group bys: one on hidden field, one on visible field.
    ViewGroupBy.objects.create(view=view, field=hidden_field, order=0)
    ViewGroupBy.objects.create(view=view, field=visible_field, order=1)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor lists views with group_bys included.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=group_bys",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    group_by_fields = [g["field"] for g in target_view["group_bys"]]
    assert hidden_field.id not in group_by_fields, (
        "Editor should not see group by on hidden field"
    )
    assert visible_field.id in group_by_fields, (
        "Editor should see group by on visible field"
    )

    # Admin sees all group bys.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=group_bys",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    group_by_fields = [g["field"] for g in target_view["group_bys"]]
    assert hidden_field.id in group_by_fields, (
        "Admin should see group by on hidden field"
    )
    assert visible_field.id in group_by_fields, (
        "Admin should see group by on visible field"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_decorations_excluded_for_editor(enterprise_data_fixture, api_client):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    # Create a decoration on the view.
    ViewDecoration.objects.create(
        view=view,
        type="left_border_color",
        value_provider_type="conditional_color",
        value_provider_conf={
            "colors": [
                {
                    "filters": [
                        {"field": hidden_field.id, "type": "equal", "value": "test"}
                    ],
                    "color": "red",
                }
            ]
        },
        order=0,
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Editor lists views with decorations included.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=decorations",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    assert len(target_view["decorations"]) == 0, "Editor should not see any decorations"

    # Admin sees decorations.
    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=decorations",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    views_json = response.json()
    target_view = [v for v in views_json if v["id"] == view.id][0]
    assert len(target_view["decorations"]) == 1, "Admin should see decorations"


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_realtime_row_created_does_not_expose_hidden_field(
    mock_broadcast_to_channel_group,
    enterprise_data_fixture,
):
    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table,
        ownership_type=RestrictedViewOwnershipType.type,
        public=False,
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=restricted_view, field=hidden_field, defaults={"hidden": True}
    )

    row = RowHandler().create_row(
        user=user,
        table=table,
        values={
            f"field_{visible_field.id}": "Visible",
            f"field_{hidden_field.id}": "Secret",
        },
    )

    # Find the restricted-view broadcast call.
    restricted_calls = [
        c
        for c in mock_broadcast_to_channel_group.delay.mock_calls
        if f"restricted-view-{restricted_view.id}" in str(c)
    ]
    assert len(restricted_calls) == 1

    payload = restricted_calls[0].args[1]
    assert payload["type"] == "rows_created"
    broadcast_row = payload["rows"][0]
    assert f"field_{visible_field.id}" in broadcast_row
    assert broadcast_row[f"field_{visible_field.id}"] == "Visible"
    assert f"field_{hidden_field.id}" not in broadcast_row, (
        "Hidden field value must not be included in the restricted view WS event"
    )


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_realtime_row_updated_does_not_expose_hidden_field(
    mock_broadcast_to_channel_group,
    enterprise_data_fixture,
):
    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table,
        ownership_type=RestrictedViewOwnershipType.type,
        public=False,
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=restricted_view, field=hidden_field, defaults={"hidden": True}
    )

    row = RowHandler().create_row(
        user=user,
        table=table,
        values={
            f"field_{visible_field.id}": "Visible",
            f"field_{hidden_field.id}": "Secret",
        },
    )

    mock_broadcast_to_channel_group.delay.reset_mock()

    RowHandler().update_row_by_id(
        user=user,
        table=table,
        row_id=row.id,
        values={
            f"field_{visible_field.id}": "Updated",
            f"field_{hidden_field.id}": "StillSecret",
        },
    )

    # Find the restricted-view broadcast call.
    restricted_calls = [
        c
        for c in mock_broadcast_to_channel_group.delay.mock_calls
        if f"restricted-view-{restricted_view.id}" in str(c)
    ]
    assert len(restricted_calls) == 1

    payload = restricted_calls[0].args[1]
    assert payload["type"] == "rows_updated"

    # Check the updated row payload.
    broadcast_row = payload["rows"][0]
    assert f"field_{visible_field.id}" in broadcast_row
    assert broadcast_row[f"field_{visible_field.id}"] == "Updated"
    assert f"field_{hidden_field.id}" not in broadcast_row, (
        "Hidden field value must not be included in the restricted view WS update event"
    )

    # Check the before-update row payload.
    old_row = payload["rows_before_update"][0]
    assert f"field_{visible_field.id}" in old_row
    assert old_row[f"field_{visible_field.id}"] == "Visible"
    assert f"field_{hidden_field.id}" not in old_row, (
        "Hidden field value must not be in rows_before_update of the restricted view "
        "WS event"
    )


@pytest.mark.django_db
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_broadcast_payload_to_all_restricted_views_no_n_plus_one_queries(
    mock_broadcast_to_channel_group,
    enterprise_data_fixture,
    premium_data_fixture,
    django_assert_num_queries,
):
    """
    Test that _broadcast_payload_to_all_restricted_views does not issue N+1
    queries when checking hidden fields across multiple restricted views.
    All view types except form are tested.
    """

    enterprise_data_fixture.enable_enterprise()
    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    visible_field = enterprise_data_fixture.create_text_field(table=table)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    restricted = RestrictedViewOwnershipType.type
    num_views_per_type = 2

    # Grid views
    for _ in range(num_views_per_type):
        view = enterprise_data_fixture.create_grid_view(
            user, table=table, ownership_type=restricted
        )
        enterprise_data_fixture.create_grid_view_field_option(
            view, visible_field, hidden=False, order=1
        )
        enterprise_data_fixture.create_grid_view_field_option(
            view, hidden_field, hidden=True, order=2
        )

    # Gallery views
    for _ in range(num_views_per_type):
        view = enterprise_data_fixture.create_gallery_view(
            user, table=table, ownership_type=restricted, create_options=False
        )
        enterprise_data_fixture.create_gallery_view_field_option(
            view, visible_field, hidden=False, order=1
        )
        enterprise_data_fixture.create_gallery_view_field_option(
            view, hidden_field, hidden=True, order=2
        )

    # Kanban views
    single_select_field = enterprise_data_fixture.create_single_select_field(
        table=table
    )
    for _ in range(num_views_per_type):
        view = premium_data_fixture.create_kanban_view(
            table=table,
            ownership_type=restricted,
            single_select_field=single_select_field,
            create_options=False,
        )
        premium_data_fixture.create_kanban_view_field_option(
            view, visible_field, hidden=False, order=1
        )
        premium_data_fixture.create_kanban_view_field_option(
            view, hidden_field, hidden=True, order=2
        )

    # Calendar views
    date_field = enterprise_data_fixture.create_date_field(table=table)
    for _ in range(num_views_per_type):
        view = premium_data_fixture.create_calendar_view(
            table=table,
            ownership_type=restricted,
            date_field=date_field,
            create_options=False,
        )
        premium_data_fixture.create_calendar_view_field_option(
            view, visible_field, hidden=False, order=1
        )
        premium_data_fixture.create_calendar_view_field_option(
            view, hidden_field, hidden=True, order=2
        )

    # Timeline views
    start_date_field = enterprise_data_fixture.create_date_field(table=table)
    end_date_field = enterprise_data_fixture.create_date_field(table=table)
    for _ in range(num_views_per_type):
        view = premium_data_fixture.create_timeline_view(
            table=table,
            ownership_type=restricted,
            start_date_field=start_date_field,
            end_date_field=end_date_field,
            create_options=False,
        )
        premium_data_fixture.create_timeline_view_field_option(
            view, visible_field, hidden=False, order=1
        )
        premium_data_fixture.create_timeline_view_field_option(
            view, hidden_field, hidden=True, order=2
        )

    total_views = num_views_per_type * 5
    payload = {"type": "field_created", "field": {"id": visible_field.id}}

    # The query count should be constant regardless of the number of views.
    # We expect:
    # 1. Base View query (with content_type select_related)
    # 2-3. Prefetch for table__field_set (table lookup + field_set lookup)
    # 4-13. One query per content type (5 types) to fetch specific view subclass
    #       rows + one prefetch query per content type for the field options
    # Total: 1 (base) + 2 (table + field_set) + 5 (specific) + 5 (options) = 13
    with django_assert_num_queries(13):
        _broadcast_payload_to_all_restricted_views(
            user, table.id, payload, field_id=visible_field.id
        )

    assert mock_broadcast_to_channel_group.delay.call_count == total_views

    mock_broadcast_to_channel_group.delay.reset_mock()

    # Now test with a hidden field — no broadcasts should be made, same query count.
    payload_hidden = {"type": "field_created", "field": {"id": hidden_field.id}}
    with django_assert_num_queries(13):
        _broadcast_payload_to_all_restricted_views(
            user, table.id, payload_hidden, field_id=hidden_field.id
        )

    assert mock_broadcast_to_channel_group.delay.call_count == 0


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_commenter_with_view_access_included_in_users_to_notify_for_comment(
    enterprise_data_fixture,
    premium_data_fixture,
    synced_roles,
):
    """
    Tests that get_users_to_notify_for_comment includes users who only have
    view-level COMMENTER access (NO_ACCESS at workspace level, COMMENTER on a
    restricted view) when they are subscribed to row comment notifications.
    """

    enterprise_data_fixture.enable_enterprise()

    owner = enterprise_data_fixture.create_user()
    view_commenter = premium_data_fixture.create_user(
        has_active_premium_license=True,
    )
    workspace = enterprise_data_fixture.create_workspace(
        user=owner, members=[view_commenter]
    )
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    commenter_role = Role.objects.get(uid="COMMENTER")
    RoleAssignmentHandler().assign_role(
        view_commenter, workspace, role=no_access_role, scope=workspace
    )

    row = RowHandler().create_row(
        owner, table, values={f"field_{text_field.id}": "visible"}
    )

    view = premium_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=view, field=text_field, type="equal", value="visible"
    )

    RoleAssignmentHandler().assign_role(
        view_commenter,
        workspace,
        role=commenter_role,
        scope=View.objects.get(id=view.id),
    )

    # Subscribe the view_commenter to notifications on this row.
    RowCommentHandler.update_row_comments_notification_mode(
        view_commenter,
        table.id,
        row.id,
        RowCommentsNotificationModes.MODE_ALL_COMMENTS.value,
        skip_permission_check=True,
    )

    row_outside = RowHandler().create_row(
        owner, table, values={f"field_{text_field.id}": "hidden"}
    )

    # Also subscribe to notifications on the row outside the view's filters.
    RowCommentHandler.update_row_comments_notification_mode(
        view_commenter,
        table.id,
        row_outside.id,
        RowCommentsNotificationModes.MODE_ALL_COMMENTS.value,
        skip_permission_check=True,
    )

    message = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "owner comment"}],
            }
        ],
    }

    # The row is within the view's filters, so the view-level commenter should
    # be included in users to notify.
    row_comment = RowCommentHandler.create_comment(owner, table.id, row.id, message)
    users_to_notify = RowCommentHandler.get_users_to_notify_for_comment(row_comment)
    assert view_commenter in users_to_notify, (
        "A user with view-level COMMENTER access who is subscribed to row comment "
        "notifications should be included when the row is within the view's filters"
    )

    # The row is outside the view's filters, so the view-level commenter should
    # NOT be included because the row is not visible in any restricted view
    # they have access to.
    row_comment_outside = RowCommentHandler.create_comment(
        owner, table.id, row_outside.id, message
    )
    users_to_notify = RowCommentHandler.get_users_to_notify_for_comment(
        row_comment_outside
    )
    assert view_commenter not in users_to_notify, (
        "A user with view-level COMMENTER access should NOT be notified for "
        "comments on rows outside the view's filters"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_users_to_notify_for_comment_no_n_plus_one_queries(
    enterprise_data_fixture,
    premium_data_fixture,
    synced_roles,
):
    """
    Verifies that increasing the number of view-level commenters does not
    increase the number of database queries executed by
    get_users_to_notify_for_comment (no N+1 problem).
    """

    enterprise_data_fixture.enable_enterprise()

    owner = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=owner)
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    commenter_role = Role.objects.get(uid="COMMENTER")

    row = RowHandler().create_row(
        owner, table, values={f"field_{text_field.id}": "visible"}
    )

    view = premium_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=view, field=text_field, type="equal", value="visible"
    )

    message = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "test"}],
            }
        ],
    }
    row_comment = RowCommentHandler.create_comment(owner, table.id, row.id, message)

    def _create_commenter():
        user = premium_data_fixture.create_user(has_active_premium_license=True)
        enterprise_data_fixture.create_user_workspace(
            user=user, workspace=workspace, order=0
        )
        RoleAssignmentHandler().assign_role(
            user, workspace, role=no_access_role, scope=workspace
        )
        RoleAssignmentHandler().assign_role(
            user,
            workspace,
            role=commenter_role,
            scope=View.objects.get(id=view.id),
        )
        RowCommentHandler.update_row_comments_notification_mode(
            user,
            table.id,
            row.id,
            RowCommentsNotificationModes.MODE_ALL_COMMENTS.value,
            skip_permission_check=True,
        )
        return user

    # Create 2 commenters and measure query count.
    _create_commenter()
    _create_commenter()

    # Warm up caches with a first call.
    RowCommentHandler.get_users_to_notify_for_comment(row_comment)

    with CaptureQueriesContext(connection) as ctx_two:
        result_two = RowCommentHandler.get_users_to_notify_for_comment(row_comment)
    assert len(result_two) == 2

    # Create 3 more commenters (5 total) and measure again.
    _create_commenter()
    _create_commenter()
    _create_commenter()

    # Warm up caches again.
    RowCommentHandler.get_users_to_notify_for_comment(row_comment)

    with CaptureQueriesContext(connection) as ctx_five:
        result_five = RowCommentHandler.get_users_to_notify_for_comment(row_comment)
    assert len(result_five) == 5

    assert len(ctx_five) == len(ctx_two), (
        f"Query count should not grow with the number of users. "
        f"2 users: {len(ctx_two)} queries, 5 users: {len(ctx_five)} queries"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("hidden", [True, False])
def test_get_row_only_loads_linked_rows_of_visible_fields(
    api_client, enterprise_data_fixture, hidden
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    editor, editor_token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[editor])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table, linked_table, link_field = enterprise_data_fixture.create_two_linked_tables(
        user=user, database=database
    )
    linked_row = RowHandler().force_create_row(user, linked_table, {})
    row = RowHandler().force_create_row(
        user, table, {link_field.db_column: [linked_row.id]}
    )
    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=link_field, defaults={"hidden": hidden}
    )
    for role, scope in [("NO_ACCESS", workspace), ("EDITOR", View(id=view.id))]:
        RoleAssignmentHandler().assign_role(
            editor, workspace, role=Role.objects.get(uid=role), scope=scope
        )

    with CaptureQueriesContext(connection) as queries:
        response = api_client.get(
            reverse(
                "api:database:rows:item",
                kwargs={"table_id": table.id, "row_id": row.id},
            )
            + f"?view={view.id}",
            HTTP_AUTHORIZATION=f"JWT {editor_token}",
        )

    assert response.status_code == HTTP_200_OK
    assert (link_field.db_column in response.json()) is not hidden
    linked_table_name = linked_table.get_database_table_name()
    loads_linked_rows = any(
        f'FROM "{linked_table_name}"' in query["sql"] for query in queries
    )
    assert loads_linked_rows is not hidden


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_row_endpoints_exclude_hidden_fields_in_response(
    api_client, enterprise_data_fixture
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    row = RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "vis",
            f"field_{hidden_field.id}": "hid",
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # GET single row - editor should not see hidden field.
    response = api_client.get(
        reverse(
            "api:database:rows:item",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert f"field_{hidden_field.id}" not in response_json

    # UPDATE single row - editor should not see hidden field in response.
    response = api_client.patch(
        reverse(
            "api:database:rows:item",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view={view.id}",
        {f"field_{visible_field.id}": "updated"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert response_json[f"field_{visible_field.id}"] == "updated"
    assert f"field_{hidden_field.id}" not in response_json

    # CREATE single row - editor should not see hidden field in response.
    response = api_client.post(
        reverse(
            "api:database:rows:list",
            kwargs={"table_id": table.id},
        )
        + f"?view={view.id}",
        {f"field_{visible_field.id}": "new_val"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert f"field_{hidden_field.id}" not in response_json

    # BATCH CREATE rows - editor should not see hidden field in response.
    response = api_client.post(
        reverse(
            "api:database:rows:batch",
            kwargs={"table_id": table.id},
        )
        + f"?view={view.id}",
        {"items": [{f"field_{visible_field.id}": "batch_val1"}]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    row_data = response_json["items"][0]
    assert f"field_{visible_field.id}" in row_data
    assert f"field_{hidden_field.id}" not in row_data

    # BATCH UPDATE rows - editor should not see hidden field in response.
    response = api_client.patch(
        reverse(
            "api:database:rows:batch",
            kwargs={"table_id": table.id},
        )
        + f"?view={view.id}",
        {"items": [{"id": row.id, f"field_{visible_field.id}": "batch_updated"}]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    row_data = response_json["items"][0]
    assert f"field_{visible_field.id}" in row_data
    assert row_data[f"field_{visible_field.id}"] == "batch_updated"
    assert f"field_{hidden_field.id}" not in row_data

    # GET ADJACENT row - editor should not see hidden field in response.
    response = api_client.get(
        reverse(
            "api:database:rows:adjacent",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view_id={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert f"field_{hidden_field.id}" not in response_json


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_adjacent_row_requires_view_and_excludes_hidden_fields(
    api_client, enterprise_data_fixture
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=view, field=hidden_field, defaults={"hidden": True}
    )

    row1 = RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "row1_vis",
            f"field_{hidden_field.id}": "row1_hid",
        },
    )
    row2 = RowHandler().create_row(
        user,
        table,
        values={
            f"field_{visible_field.id}": "row2_vis",
            f"field_{hidden_field.id}": "row2_hid",
        },
    )

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    workspace = table.database.workspace
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    # Without view_id, the editor should NOT have access (no table-level perm).
    response = api_client.get(
        reverse(
            "api:database:rows:adjacent",
            kwargs={"table_id": table.id, "row_id": row1.id},
        ),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED

    # With view_id, the editor should have access and hidden fields excluded.
    response = api_client.get(
        reverse(
            "api:database:rows:adjacent",
            kwargs={"table_id": table.id, "row_id": row1.id},
        )
        + f"?view_id={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert response_json[f"field_{visible_field.id}"] == "row2_vis"
    assert f"field_{hidden_field.id}" not in response_json

    # Builder should see hidden fields when using the same view.
    response = api_client.get(
        reverse(
            "api:database:rows:adjacent",
            kwargs={"table_id": table.id, "row_id": row1.id},
        )
        + f"?view_id={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert f"field_{visible_field.id}" in response_json
    assert f"field_{hidden_field.id}" in response_json


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_when_restricted_view_updated_force_view_refresh_is_broadcasted(
    mock_broadcast_to_channel_group,
    enterprise_data_fixture,
):
    enterprise_data_fixture.enable_enterprise()

    user = enterprise_data_fixture.create_user()
    table = enterprise_data_fixture.create_database_table(user=user)
    restricted_view = enterprise_data_fixture.create_grid_view(
        table=table,
        ownership_type=RestrictedViewOwnershipType.type,
    )

    mock_broadcast_to_channel_group.delay.reset_mock()

    ViewHandler().update_view(user=user, view=restricted_view, name="Updated name")

    restricted_channel = f"restricted-view-{restricted_view.id}"
    restricted_call = None
    for c in mock_broadcast_to_channel_group.delay.call_args_list:
        if c[0][0] == restricted_channel:
            restricted_call = c
            break
    assert restricted_call is not None, f"No broadcast to {restricted_channel} found"

    payload = restricted_call[0][1]
    assert payload["type"] == "force_view_refresh_and_default_values"
    assert payload["view_id"] == restricted_view.id


def _setup_default_values_test(enterprise_data_fixture):
    """
    Helper that creates a workspace with an admin (builder) and a second user,
    a table with a visible and a hidden field, a restricted view with hidden
    field configuration, and a default value on each field. Returns a dict with
    all the objects needed by the tests.
    """

    enterprise_data_fixture.enable_enterprise()

    admin, admin_token = enterprise_data_fixture.create_user_and_token()
    other_user, other_token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(
        user=admin, members=[other_user]
    )
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)
    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )

    _set_field_hidden(view, hidden_field, visible_fields=[visible_field])

    ViewHandler().update_view_default_values(
        user=admin,
        view=view,
        items=[
            {
                "field": visible_field.id,
                "enabled": True,
                "value": "visible default",
            },
            {
                "field": hidden_field.id,
                "enabled": True,
                "value": "hidden default",
            },
        ],
    )

    return {
        "admin": admin,
        "admin_token": admin_token,
        "other_user": other_user,
        "other_token": other_token,
        "workspace": workspace,
        "table": table,
        "visible_field": visible_field,
        "hidden_field": hidden_field,
        "view": view,
    }


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_default_values_list_views_builder_sees_all(
    enterprise_data_fixture, api_client
):
    ctx = _setup_default_values_test(enterprise_data_fixture)

    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": ctx["table"].id})
        + "?include=default_row_values",
        HTTP_AUTHORIZATION=f"JWT {ctx['admin_token']}",
    )
    assert response.status_code == HTTP_200_OK
    data = response.json()
    view_data = next(v for v in data if v["id"] == ctx["view"].id)
    default_values = view_data["default_row_values"]
    field_ids = {dv["field"] for dv in default_values}
    assert ctx["visible_field"].id in field_ids
    assert ctx["hidden_field"].id in field_ids


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_default_values_list_views_editor_sees_visible_only(
    enterprise_data_fixture, api_client
):
    ctx = _setup_default_values_test(enterprise_data_fixture)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    editor_role = Role.objects.get(uid="EDITOR")
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=no_access_role,
        scope=ctx["workspace"],
    )
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=editor_role,
        scope=View.objects.get(id=ctx["view"].id),
    )

    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": ctx["table"].id})
        + "?include=default_row_values",
        HTTP_AUTHORIZATION=f"JWT {ctx['other_token']}",
    )
    assert response.status_code == HTTP_200_OK
    data = response.json()
    view_data = next(v for v in data if v["id"] == ctx["view"].id)
    default_values = view_data["default_row_values"]
    field_ids = {dv["field"] for dv in default_values}
    assert ctx["visible_field"].id in field_ids
    assert ctx["hidden_field"].id not in field_ids


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_default_values_list_views_viewer_sees_none(
    enterprise_data_fixture, api_client
):
    ctx = _setup_default_values_test(enterprise_data_fixture)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    viewer_role = Role.objects.get(uid="VIEWER")
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=no_access_role,
        scope=ctx["workspace"],
    )
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=viewer_role,
        scope=View.objects.get(id=ctx["view"].id),
    )

    response = api_client.get(
        reverse("api:database:views:list", kwargs={"table_id": ctx["table"].id})
        + "?include=default_row_values",
        HTTP_AUTHORIZATION=f"JWT {ctx['other_token']}",
    )
    assert response.status_code == HTTP_200_OK
    data = response.json()
    view_data = next(v for v in data if v["id"] == ctx["view"].id)
    default_values = view_data["default_row_values"]
    assert default_values == []


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_default_values_list_views_no_n_plus_one_queries(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    admin, admin_token = enterprise_data_fixture.create_user_and_token()
    editor_user, editor_token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(
        user=admin, members=[editor_user]
    )
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    editor_role = Role.objects.get(uid="EDITOR")
    RoleAssignmentHandler().assign_role(
        editor_user, workspace, role=no_access_role, scope=workspace
    )

    def _create_restricted_view_with_defaults():
        view = enterprise_data_fixture.create_grid_view(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )
        _set_field_hidden(view, hidden_field, visible_fields=[visible_field])
        ViewHandler().update_view_default_values(
            user=admin,
            view=view,
            items=[
                {"field": visible_field.id, "enabled": True, "value": "vis"},
                {"field": hidden_field.id, "enabled": True, "value": "hid"},
            ],
        )
        RoleAssignmentHandler().assign_role(
            editor_user,
            workspace,
            role=editor_role,
            scope=View.objects.get(id=view.id),
        )
        return view

    # Create one view and measure the query count.
    _create_restricted_view_with_defaults()

    url = (
        reverse("api:database:views:list", kwargs={"table_id": table.id})
        + "?include=default_row_values"
    )

    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {editor_token}")
    assert response.status_code == HTTP_200_OK
    # Warm up caches (content types, etc.) by making the first request above.

    with CaptureQueriesContext(connection) as context_one_view:
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {editor_token}")
    assert response.status_code == HTTP_200_OK
    baseline_query_count = len(context_one_view)

    # Create two more views.
    _create_restricted_view_with_defaults()
    _create_restricted_view_with_defaults()

    with CaptureQueriesContext(connection) as context_three_views:
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {editor_token}")
    assert response.status_code == HTTP_200_OK
    three_views_query_count = len(context_three_views)

    # Verify all three views have filtered default values (only visible field).
    data = response.json()
    for view_data in data:
        default_values = view_data["default_row_values"]
        assert len(default_values) == 1
        assert default_values[0]["field"] == visible_field.id

    # The query count should be the same regardless of view count.
    assert three_views_query_count == baseline_query_count


def _setup_prepare_views_field_options_test(enterprise_data_fixture, view_count=3):
    enterprise_data_fixture.enable_enterprise()

    admin = enterprise_data_fixture.create_user()
    editor_user = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(
        user=admin, members=[editor_user]
    )
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    visible_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    hidden_field = enterprise_data_fixture.create_text_field(table=table)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    editor_role = Role.objects.get(uid="EDITOR")
    RoleAssignmentHandler().assign_role(
        editor_user, workspace, role=no_access_role, scope=workspace
    )

    views = []
    for _ in range(view_count):
        view = enterprise_data_fixture.create_grid_view(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )
        _set_field_hidden(view, hidden_field, visible_fields=[visible_field])
        RoleAssignmentHandler().assign_role(
            editor_user,
            workspace,
            role=editor_role,
            scope=View.objects.get(id=view.id),
        )
        views.append(view)

    return editor_user, hidden_field, views


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_prepare_views_for_user_prefetches_field_options_in_bulk(
    enterprise_data_fixture,
):
    editor_user, hidden_field, views = _setup_prepare_views_field_options_test(
        enterprise_data_fixture
    )

    # Fetch the views without the field options prefetched, like the list views
    # API endpoint does because it doesn't include them in the response.
    views = list(GridView.objects.filter(id__in=[v.id for v in views]))
    assert all(
        "gridviewfieldoptions_set" not in getattr(v, "_prefetched_objects_cache", {})
        for v in views
    )

    with CaptureQueriesContext(connection) as context:
        prepared = RestrictedViewOwnershipType().prepare_views_for_user(
            editor_user, views, includes=set()
        )

    field_option_queries = [
        query["sql"]
        for query in context.captured_queries
        if "database_gridviewfieldoptions" in query["sql"]
    ]
    assert len(field_option_queries) == 1

    # The hidden fields must have been computed correctly from the prefetched
    # field options.
    for view in prepared:
        assert view._hidden_field_ids == {hidden_field.id}


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_prepare_views_for_user_does_not_refetch_prefetched_field_options(
    enterprise_data_fixture,
):
    editor_user, hidden_field, views = _setup_prepare_views_field_options_test(
        enterprise_data_fixture
    )

    views = list(
        GridView.objects.filter(id__in=[v.id for v in views]).prefetch_related(
            "gridviewfieldoptions_set"
        )
    )
    assert all("gridviewfieldoptions_set" in v._prefetched_objects_cache for v in views)

    with CaptureQueriesContext(connection) as context:
        prepared = RestrictedViewOwnershipType().prepare_views_for_user(
            editor_user, views, includes=set()
        )

    field_option_queries = [
        query["sql"]
        for query in context.captured_queries
        if "database_gridviewfieldoptions" in query["sql"]
    ]
    assert len(field_option_queries) == 0

    for view in prepared:
        assert view._hidden_field_ids == {hidden_field.id}


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_default_values_get_view_editor_sees_visible_only(
    enterprise_data_fixture, api_client
):
    ctx = _setup_default_values_test(enterprise_data_fixture)

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    editor_role = Role.objects.get(uid="EDITOR")
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=no_access_role,
        scope=ctx["workspace"],
    )
    RoleAssignmentHandler().assign_role(
        ctx["other_user"],
        ctx["workspace"],
        role=editor_role,
        scope=View.objects.get(id=ctx["view"].id),
    )

    response = api_client.get(
        reverse("api:database:views:item", kwargs={"view_id": ctx["view"].id})
        + "?include=default_row_values",
        HTTP_AUTHORIZATION=f"JWT {ctx['other_token']}",
    )
    assert response.status_code == HTTP_200_OK
    data = response.json()
    default_values = data["default_row_values"]
    field_ids = {dv["field"] for dv in default_values}
    assert ctx["visible_field"].id in field_ids
    assert ctx["hidden_field"].id not in field_ids


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_with_view_access_can_list_rows_for_all_view_types(
    enterprise_data_fixture,
    premium_data_fixture,
    api_client,
):
    """
    Tests that a user who has NO_ACCESS at workspace level but EDITOR on a
    specific restricted view can still list rows through all view type
    endpoints via the view-level permission fallback.
    """

    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    editor_role = Role.objects.get(uid="EDITOR")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )

    RowHandler().create_row(user, table, values={f"field_{text_field.id}": "a"})

    for view_type in view_type_registry.get_all():
        if view_type.type not in view_type_url_mapping:
            continue

        view_path, fixture_create, response_path = view_type_url_mapping[view_type.type]

        view = getattr(premium_data_fixture, fixture_create)(
            table=table, ownership_type=RestrictedViewOwnershipType.type
        )

        RoleAssignmentHandler().assign_role(
            user2,
            workspace,
            role=editor_role,
            scope=View.objects.get(id=view.id),
        )

        for field in table.field_set.all():
            if field.specific_class == DateField:
                table.get_model().objects.all().update(
                    **{f"field_{field.id}": datetime(2021, 1, 1)}
                )

        query_param = "?from_timestamp=2021-01-01&to_timestamp=2021-02-01"
        response = api_client.get(
            reverse(view_path, kwargs={"view_id": view.id}) + query_param,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token2}",
        )
        assert response.status_code == HTTP_200_OK, (
            f"Editor with view-level access should be able to list rows in "
            f"{view_type.type}"
        )
        response_json = response.json()
        rows = get_value_at_path(response_json, response_path)
        assert len(rows) == 1, f"Editor should see the row in {view_type.type}"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_with_view_access_can_comment_on_rows(
    enterprise_data_fixture,
    premium_data_fixture,
    api_client,
    synced_roles,
):
    """
    Tests that a user who has NO_ACCESS at workspace level but COMMENTER on a
    specific restricted view can create, read, update, and delete comments on
    rows that match the view's filters.
    """

    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    user2, token2 = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True,
    )
    workspace = enterprise_data_fixture.create_workspace(user=user, members=[user2])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    text_field = enterprise_data_fixture.create_text_field(table=table, primary=True)

    commenter_role = Role.objects.get(uid="COMMENTER")
    no_access_role = Role.objects.get(uid="NO_ACCESS")
    RoleAssignmentHandler().assign_role(
        user2, workspace, role=no_access_role, scope=workspace
    )

    row = RowHandler().create_row(
        user, table, values={f"field_{text_field.id}": "visible"}
    )
    row_outside = RowHandler().create_row(
        user, table, values={f"field_{text_field.id}": "hidden"}
    )

    view = premium_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=view, field=text_field, type="equal", value="visible"
    )

    RoleAssignmentHandler().assign_role(
        user2,
        workspace,
        role=commenter_role,
        scope=View.objects.get(id=view.id),
    )

    # User2 can create a comment on a row that matches the view's filters.
    message = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "test comment"}]}
        ],
    }
    response = api_client.post(
        reverse(
            "api:premium:row_comments:list",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view={view.id}",
        {"message": message},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == 200, (
        f"Commenter with view-level access should be able to create a comment: "
        f"{response.json()}"
    )
    comment_id = response.json()["id"]

    # User2 can read comments on the row.
    response = api_client.get(
        reverse(
            "api:premium:row_comments:list",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1

    # User2 can update their own comment.
    updated_message = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "updated comment"}],
            }
        ],
    }
    response = api_client.patch(
        reverse(
            "api:premium:row_comments:item",
            kwargs={"table_id": table.id, "comment_id": comment_id},
        )
        + f"?view={view.id}",
        {"message": updated_message},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == 200

    # User2 can delete their own comment.
    response = api_client.delete(
        reverse(
            "api:premium:row_comments:item",
            kwargs={"table_id": table.id, "comment_id": comment_id},
        )
        + f"?view={view.id}",
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == 200

    # User2 can update notification mode on a row within the view's filters.
    response = api_client.put(
        reverse(
            "api:premium:row_comments:notification_mode",
            kwargs={"table_id": table.id, "row_id": row.id},
        )
        + f"?view={view.id}",
        {"mode": "all"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code == 204, (
        f"Commenter with view-level access should be able to update notification "
        f"mode: {response.json() if response.status_code != 204 else ''}"
    )

    # User2 cannot update notification mode on a row outside the view's filters.
    response = api_client.put(
        reverse(
            "api:premium:row_comments:notification_mode",
            kwargs={"table_id": table.id, "row_id": row_outside.id},
        )
        + f"?view={view.id}",
        {"mode": "all"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code != 204, (
        "Commenter should not be able to update notification mode on a row "
        "outside the view's filters"
    )

    # User2 cannot create a comment on a row outside the view's filters.
    response = api_client.post(
        reverse(
            "api:premium:row_comments:list",
            kwargs={"table_id": table.id, "row_id": row_outside.id},
        )
        + f"?view={view.id}",
        {"message": message},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token2}",
    )
    assert response.status_code != 200, (
        "Commenter should not be able to comment on a row outside the view's filters"
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_cannot_create_form_view_with_restricted_ownership_type(
    enterprise_data_fixture, api_client
):
    enterprise_data_fixture.enable_enterprise()

    user, token = enterprise_data_fixture.create_user_and_token()
    table = enterprise_data_fixture.create_database_table(user=user)

    response = api_client.post(
        reverse("api:database:views:list", kwargs={"table_id": table.id}),
        {
            "name": "Test Form",
            "type": "form",
            "ownership_type": "restricted",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert (
        response.json()["error"]
        == "ERROR_VIEW_OWNERSHIP_TYPE_INCOMPATIBLE_WITH_VIEW_TYPE"
    )


@pytest.fixture
def restricted_view_editor_setup(enterprise_data_fixture):
    """
    Sets up a restricted view where editor has NO_ACCESS at workspace level
    but EDITOR role on the view. Returns (admin, editor, session_id, table,
    name_field, view).
    """

    enterprise_data_fixture.enable_enterprise()

    admin = enterprise_data_fixture.create_user()
    session_id = "editor-session"
    editor = enterprise_data_fixture.create_user(session_id=session_id)
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[editor])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    name_field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )

    no_access_role = Role.objects.get(uid="NO_ACCESS")
    editor_role = Role.objects.get(uid="EDITOR")
    RoleAssignmentHandler().assign_role(
        editor, workspace, role=no_access_role, scope=workspace
    )
    RoleAssignmentHandler().assign_role(
        editor,
        workspace,
        role=editor_role,
        scope=View.objects.get(id=view.id),
    )

    return admin, editor, session_id, table, name_field, view


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_update_row(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original"}
    )

    action_type_registry.get_by_type(UpdateRowActionType).do(
        editor,
        table,
        row_id=row.id,
        values={f"field_{name_field.id}": "updated"},
        view=view,
    )

    row.refresh_from_db()
    assert getattr(row, f"field_{name_field.id}") == "updated"

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None

    row.refresh_from_db()
    assert getattr(row, f"field_{name_field.id}") == "original"


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_update_row(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original"}
    )

    action_type_registry.get_by_type(UpdateRowActionType).do(
        editor,
        table,
        row_id=row.id,
        values={f"field_{name_field.id}": "updated"},
        view=view,
    )

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None

    row.refresh_from_db()
    assert getattr(row, f"field_{name_field.id}") == "updated"


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_update_rows(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row_one = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original1"}
    )
    row_two = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original2"}
    )

    action_type_registry.get_by_type(UpdateRowsActionType).do(
        editor,
        table,
        [
            {"id": row_one.id, f"field_{name_field.id}": "updated1"},
            {"id": row_two.id, f"field_{name_field.id}": "updated2"},
        ],
        view=view,
    )

    row_one.refresh_from_db()
    row_two.refresh_from_db()
    assert getattr(row_one, f"field_{name_field.id}") == "updated1"
    assert getattr(row_two, f"field_{name_field.id}") == "updated2"

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None

    row_one.refresh_from_db()
    row_two.refresh_from_db()
    assert getattr(row_one, f"field_{name_field.id}") == "original1"
    assert getattr(row_two, f"field_{name_field.id}") == "original2"


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_update_rows(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row_one = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original1"}
    )
    row_two = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "original2"}
    )

    action_type_registry.get_by_type(UpdateRowsActionType).do(
        editor,
        table,
        [
            {"id": row_one.id, f"field_{name_field.id}": "updated1"},
            {"id": row_two.id, f"field_{name_field.id}": "updated2"},
        ],
        view=view,
    )

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None

    row_one.refresh_from_db()
    row_two.refresh_from_db()
    assert getattr(row_one, f"field_{name_field.id}") == "updated1"
    assert getattr(row_two, f"field_{name_field.id}") == "updated2"


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_create_row(restricted_view_editor_setup):
    _, editor, session_id, table, name_field, view = restricted_view_editor_setup

    model = table.get_model()
    row = action_type_registry.get_by_type(CreateRowActionType).do(
        editor,
        table,
        values={f"field_{name_field.id}": "new"},
        view=view,
    )

    assert model.objects.filter(id=row.id).exists()

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None
    assert not model.objects.filter(id=row.id).exists()


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_create_rows(restricted_view_editor_setup):
    _, editor, session_id, table, name_field, view = restricted_view_editor_setup

    model = table.get_model()
    result = action_type_registry.get_by_type(CreateRowsActionType).do(
        editor,
        table,
        rows_values=[
            {f"field_{name_field.id}": "row1"},
            {f"field_{name_field.id}": "row2"},
        ],
        view=view,
    )

    row_ids = [r.id for r in result]
    assert model.objects.filter(id__in=row_ids).count() == 2

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None
    assert model.objects.filter(id__in=row_ids).count() == 0


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_create_row(restricted_view_editor_setup):
    _, editor, session_id, table, name_field, view = restricted_view_editor_setup

    model = table.get_model()
    row = action_type_registry.get_by_type(CreateRowActionType).do(
        editor,
        table,
        values={f"field_{name_field.id}": "new"},
        view=view,
    )

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert not model.objects.filter(id=row.id).exists()

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None
    assert model.objects.filter(id=row.id).exists()


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_create_rows(restricted_view_editor_setup):
    _, editor, session_id, table, name_field, view = restricted_view_editor_setup

    model = table.get_model()
    result = action_type_registry.get_by_type(CreateRowsActionType).do(
        editor,
        table,
        rows_values=[
            {f"field_{name_field.id}": "row1"},
            {f"field_{name_field.id}": "row2"},
        ],
        view=view,
    )

    row_ids = [r.id for r in result]

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert model.objects.filter(id__in=row_ids).count() == 0

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None
    assert model.objects.filter(id__in=row_ids).count() == 2


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_delete_row(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "to-delete"}
    )

    model = table.get_model()
    action_type_registry.get_by_type(DeleteRowActionType).do(
        editor,
        table,
        row.id,
        view=view,
    )
    assert not model.objects.filter(id=row.id).exists()

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None
    assert model.objects.filter(id=row.id).exists()


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_delete_row(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "to-delete"}
    )

    model = table.get_model()
    action_type_registry.get_by_type(DeleteRowActionType).do(
        editor,
        table,
        row.id,
        view=view,
    )

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert model.objects.filter(id=row.id).exists()

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None
    assert not model.objects.filter(id=row.id).exists()


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_undo_delete_rows(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row_one = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "del1"}
    )
    row_two = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "del2"}
    )

    model = table.get_model()
    action_type_registry.get_by_type(DeleteRowsActionType).do(
        editor,
        table,
        [row_one.id, row_two.id],
        view=view,
    )
    assert model.objects.filter(id__in=[row_one.id, row_two.id]).count() == 0

    actions_undone = ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_undone) == 1
    assert actions_undone[0].error is None
    assert model.objects.filter(id__in=[row_one.id, row_two.id]).count() == 2


@pytest.mark.django_db
@pytest.mark.undo_redo
@override_settings(DEBUG=True)
def test_editor_on_restricted_view_can_redo_delete_rows(restricted_view_editor_setup):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup

    row_one = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "del1"}
    )
    row_two = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "del2"}
    )

    model = table.get_model()
    action_type_registry.get_by_type(DeleteRowsActionType).do(
        editor,
        table,
        [row_one.id, row_two.id],
        view=view,
    )

    ActionHandler.undo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )
    assert model.objects.filter(id__in=[row_one.id, row_two.id]).count() == 2

    actions_redone = ActionHandler.redo(
        editor, [TableActionScopeType.value(table_id=table.id)], session_id
    )

    assert len(actions_redone) == 1
    assert actions_redone[0].error is None
    assert model.objects.filter(id__in=[row_one.id, row_two.id]).count() == 0


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_batch_update_response_includes_hidden_rows(
    api_client, enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    row_1, row_2 = (
        RowHandler()
        .create_rows(
            admin,
            table,
            [{f"field_{name_field.id}": "keep"}, {f"field_{name_field.id}": "keep"}],
        )
        .created_rows
    )

    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    response = api_client.patch(
        f"{url}?include_metadata=true&view={view.id}",
        {
            "items": [
                {"id": row_1.id, f"field_{name_field.id}": "drop"},
                {"id": row_2.id, f"field_{name_field.id}": "keep"},
            ]
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(editor)}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["metadata"]["hidden_row_ids"] == [row_1.id]


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("can_read", [True, False])
def test_batch_update_response_excludes_hidden_rows_if_token_cannot_read(
    api_client, enterprise_data_fixture, restricted_view_editor_setup, can_read
):
    admin, _, _, table, name_field, view = restricted_view_editor_setup
    workspace = table.database.workspace
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "drop"}
    )
    table_editor = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(
        user=table_editor, workspace=workspace, permissions="BUILDER"
    )
    RoleAssignmentHandler().assign_role(
        table_editor,
        workspace,
        role=Role.objects.get(uid="EDITOR"),
        scope=table,
    )
    token = TokenHandler().create_token(table_editor, workspace, "Token")
    TokenHandler().update_token_permissions(
        table_editor,
        token,
        create=False,
        read=[table] if can_read else False,
        update=[table],
        delete=False,
    )

    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    response = api_client.patch(
        f"{url}?include_metadata=true&view={view.id}",
        {"items": [{"id": row.id}]},
        format="json",
        HTTP_AUTHORIZATION=f"Token {token.key}",
    )

    assert response.status_code == HTTP_200_OK
    metadata = response.json()["metadata"]
    if can_read:
        assert metadata["hidden_row_ids"] == [row.id]
    else:
        assert "hidden_row_ids" not in metadata


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_batch_create_response_includes_hidden_rows(
    api_client, enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )

    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    response = api_client.post(
        f"{url}?include_metadata=true&view={view.id}",
        {
            "items": [
                {f"field_{name_field.id}": "keep"},
                {f"field_{name_field.id}": "drop"},
            ]
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(editor)}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["metadata"]["hidden_row_ids"] == [
        response_json["items"][1]["id"]
    ]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_batch_update_response_excludes_hidden_rows_if_not_enforced(
    api_client, enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    row = RowHandler().create_row(
        admin, table, values={f"field_{name_field.id}": "keep"}
    )
    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    items = {"items": [{"id": row.id, f"field_{name_field.id}": "drop"}]}

    # The admin knows the filters, so it can determine visibility by itself.
    response = api_client.patch(
        f"{url}?include_metadata=true&view={view.id}",
        items,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(admin)}",
    )
    assert response.status_code == HTTP_200_OK
    assert "hidden_row_ids" not in response.json()["metadata"]

    response = api_client.patch(
        f"{url}?include_metadata=true",
        items,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(admin)}",
    )
    assert response.status_code == HTTP_200_OK
    assert "hidden_row_ids" not in response.json()["metadata"]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_editor_batch_update_reports_row_hidden_by_dependant_formula_filter(
    api_client, enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    formula_field = FieldHandler().create_field(
        admin, table, "formula", name="mirror", formula=f"field('{name_field.name}')"
    )
    enterprise_data_fixture.create_view_filter(
        view=view, field=formula_field, type="equal", value="keep"
    )
    row = RowHandler().create_row(admin, table, values={name_field.db_column: "keep"})

    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    response = api_client.patch(
        f"{url}?include_metadata=true&view={view.id}",
        {"items": [{"id": row.id, name_field.db_column: "drop"}]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(editor)}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["metadata"]["hidden_row_ids"] == [row.id]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_batch_update_response_ignores_restricted_view_of_another_table(
    api_client, enterprise_data_fixture
):
    enterprise_data_fixture.enable_enterprise()
    admin = enterprise_data_fixture.create_user()
    editor = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[editor])
    RoleAssignmentHandler().assign_role(
        editor, workspace, role=Role.objects.get(uid="EDITOR"), scope=workspace
    )
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    field = enterprise_data_fixture.create_text_field(table=table, primary=True)
    other_table = enterprise_data_fixture.create_database_table(database=database)
    other_field = enterprise_data_fixture.create_text_field(
        table=other_table, primary=True
    )
    other_view = enterprise_data_fixture.create_grid_view(
        table=other_table, ownership_type=RestrictedViewOwnershipType.type
    )
    enterprise_data_fixture.create_view_filter(
        view=other_view, field=other_field, type="equal", value="keep"
    )
    assert RestrictedViewOwnershipType().enforce_apply_filters(editor, other_view)
    row = RowHandler().create_row(admin, table, values={field.db_column: "keep"})

    url = reverse("api:database:rows:batch", kwargs={"table_id": table.id})
    response = api_client.patch(
        f"{url}?include_metadata=true&view={other_view.id}",
        {"items": [{"id": row.id, field.db_column: "drop"}]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {enterprise_data_fixture.generate_token(editor)}",
    )
    assert response.status_code == HTTP_200_OK
    assert "hidden_row_ids" not in response.json()["metadata"]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_hidden_row_ids_returns_hidden_ids_in_input_order(
    enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    keep_1, drop_1, drop_2, keep_2 = (
        RowHandler()
        .create_rows(
            admin,
            table,
            [
                {name_field.db_column: value}
                for value in ["keep", "drop", "drop", "keep"]
            ],
        )
        .created_rows
    )

    hidden_row_ids = ViewHandler().get_hidden_row_ids(
        editor,
        view,
        table.get_model(),
        [drop_2.id, keep_1.id, drop_1.id, keep_2.id],
    )

    assert hidden_row_ids == [drop_2.id, drop_1.id]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_hidden_row_ids_returns_none_if_filters_not_enforced(
    enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    row = RowHandler().create_row(admin, table, values={name_field.db_column: "drop"})

    assert (
        ViewHandler().get_hidden_row_ids(admin, view, table.get_model(), [row.id])
        is None
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_hidden_row_ids_returns_none_for_a_builder(
    enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    workspace = table.database.workspace
    builder = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(user=builder, workspace=workspace)
    RoleAssignmentHandler().assign_role(
        builder, workspace, role=Role.objects.get(uid="BUILDER"), scope=workspace
    )
    row = RowHandler().create_row(admin, table, values={name_field.db_column: "drop"})

    assert (
        ViewHandler().get_hidden_row_ids(builder, view, table.get_model(), [row.id])
        is None
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_hidden_row_ids_returns_none_for_another_table(
    enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    other_table = enterprise_data_fixture.create_database_table(database=table.database)
    other_row = RowHandler().create_row(admin, other_table)

    assert (
        ViewHandler().get_hidden_row_ids(
            editor, view, other_table.get_model(), [other_row.id]
        )
        is None
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_get_hidden_row_ids_returns_empty_if_filters_disabled(
    enterprise_data_fixture, restricted_view_editor_setup
):
    admin, editor, session_id, table, name_field, view = restricted_view_editor_setup
    enterprise_data_fixture.create_view_filter(
        view=view, field=name_field, type="equal", value="keep"
    )
    view.filters_disabled = True
    view.save()
    row = RowHandler().create_row(admin, table, values={name_field.db_column: "drop"})

    assert (
        ViewHandler().get_hidden_row_ids(editor, view, table.get_model(), [row.id])
        == []
    )


@pytest.fixture
def hidden_salary_views(enterprise_data_fixture, premium_data_fixture, api_client):
    enterprise_data_fixture.enable_enterprise()
    owner = enterprise_data_fixture.create_user()
    user, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=owner, members=[user])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    name = enterprise_data_fixture.create_text_field(table=table, primary=True)
    salary = enterprise_data_fixture.create_number_field(table=table)
    team = enterprise_data_fixture.create_single_select_field(table=table)
    start = enterprise_data_fixture.create_date_field(table=table)
    end = enterprise_data_fixture.create_date_field(table=table)
    rows = {
        person: RowHandler().create_row(
            owner,
            table,
            values={
                name.db_column: person,
                salary.db_column: pay,
                start.db_column: day,
                end.db_column: day,
            },
        )
        for person, pay, day in [
            ("Ada", 70000, "2026-01-05"),
            ("Cy", 120000, "2026-01-06"),
            ("Bo", 50000, "2026-01-07"),
        ]
    }
    restricted = RestrictedViewOwnershipType.type
    views = {
        "grid": enterprise_data_fixture.create_grid_view(
            table=table, ownership_type=restricted
        ),
        "gallery": enterprise_data_fixture.create_gallery_view(
            table=table, ownership_type=restricted
        ),
        "kanban": premium_data_fixture.create_kanban_view(
            table=table, ownership_type=restricted, single_select_field=team
        ),
        "calendar": premium_data_fixture.create_calendar_view(
            table=table, ownership_type=restricted, date_field=start
        ),
        "timeline": premium_data_fixture.create_timeline_view(
            table=table,
            ownership_type=restricted,
            start_date_field=start,
            end_date_field=end,
        ),
    }
    for view in views.values():
        _set_field_hidden(view, salary, [name, team, start, end])
    GridViewFieldOptions.objects.filter(grid_view=views["grid"], field=name).update(
        aggregation_type="not_empty_count", aggregation_raw_type="not_empty_count"
    )
    urls = {
        kind: reverse(f"api:database:views:{kind}:list", kwargs={"view_id": view.id})
        for kind, view in views.items()
    }
    grid = {"view_id": views["grid"].id}
    urls["group_by_data"] = reverse(
        "api:database:views:grid:group-by-data", kwargs=grid
    )
    urls["totals"] = reverse("api:database:views:grid:field-aggregations", kwargs=grid)
    urls["group_by_data_totals"] = urls["group_by_data"]
    totals_query = {
        "totals": {"include": "total"},
        "group_by_data_totals": {"group_by": name.db_column, "include_totals": "true"},
    }

    def ask(role, path, query):
        RoleAssignmentHandler().assign_role(
            user, workspace, role=Role.objects.get(uid="NO_ACCESS"), scope=workspace
        )
        for view in views.values():
            RoleAssignmentHandler().assign_role(
                user,
                workspace,
                role=Role.objects.get(uid=role),
                scope=View.objects.get(id=view.id),
            )
        response = api_client.get(path, query, HTTP_AUTHORIZATION=f"JWT {token}")
        if response.status_code >= 400:
            return response.status_code, response.json()["error"]
        return response.status_code, response.json() if response.content else None

    calendar_range = {
        "from_timestamp": "2026-01-01T00:00:00Z",
        "to_timestamp": "2026-02-01T00:00:00Z",
    }

    def count(role, kind, query):
        status, body = ask(role, urls[kind], {**totals_query[kind], **query})
        return status, body.get(
            "total", body.get("aggregations", {}).get(name.db_column)
        )

    def names(role, kind, query=None):
        if kind in totals_query:
            return count(role, kind, query or {})
        if kind == "calendar":
            query = {**calendar_range, **(query or {})}
        status, body = ask(role, urls[kind], query or {})
        if status != HTTP_200_OK:
            return status, body
        groups = body["rows"].values() if "rows" in body else [body]
        return status, [
            row[name.db_column] for group in groups for row in group.get("results", [])
        ]

    def next_row(role, person, query=None):
        path = reverse(
            "api:database:rows:adjacent",
            kwargs={"table_id": table.id, "row_id": rows[person].id},
        )
        status, body = ask(role, path, {"view_id": views["grid"].id, **(query or {})})
        return status, body[name.db_column] if status == HTTP_200_OK else body

    def total(role, aggregation):
        path = reverse(
            "api:database:views:grid:field-aggregation",
            kwargs={"view_id": views["grid"].id, "field_id": salary.id},
        )
        status, body = ask(role, path, {"type": aggregation})
        return status, body["value"] if status == HTTP_200_OK else body

    return SimpleNamespace(
        name=name,
        salary=salary,
        views=views,
        names=names,
        next_row=next_row,
        total=total,
    )


def _filter_param(field):
    return {f"filter__field_{field.id}__higher_than": "100000"}


def _filters_json(field):
    return {
        "filters": json.dumps(
            {
                "filter_type": "AND",
                "groups": [],
                "filters": [
                    {"field": field.id, "type": "higher_than", "value": "100000"}
                ],
            }
        )
    }


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "role,aggregation,expected",
    [
        (role, aggregation, (HTTP_404_NOT_FOUND, "ERROR_FIELD_DOES_NOT_EXIST"))
        for role in ("VIEWER", "EDITOR")
        for aggregation in ("sum", "max", "distribution")
    ]
    + [("BUILDER", "sum", (HTTP_200_OK, 240000))],
)
def test_single_field_aggregation_of_hidden_field(
    hidden_salary_views, role, aggregation, expected
):
    assert hidden_salary_views.total(role, aggregation) == expected


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("make_filter", [_filter_param, _filters_json])
@pytest.mark.parametrize(
    "role,kind,expected",
    [
        (role, kind, (HTTP_400_BAD_REQUEST, "ERROR_FILTER_FIELD_NOT_FOUND"))
        for role in ("VIEWER", "EDITOR")
        for kind in (
            "grid",
            "group_by_data",
            "gallery",
            "kanban",
            "calendar",
            "timeline",
        )
    ]
    + [("BUILDER", "grid", (HTTP_200_OK, ["Cy"]))],
)
def test_adhoc_filter_on_hidden_field(
    hidden_salary_views, make_filter, role, kind, expected
):
    s = hidden_salary_views
    assert s.names(role, kind, make_filter(s.salary)) == expected


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
@pytest.mark.parametrize(
    "kind,param",
    [
        ("grid", "order_by"),
        ("grid", "group_by"),
        ("gallery", "order_by"),
        ("timeline", "order_by"),
    ],
)
def test_adhoc_order_by_hidden_field(hidden_salary_views, role, kind, param):
    s = hidden_salary_views
    assert s.names(role, kind, {param: s.salary.db_column}) == (
        HTTP_400_BAD_REQUEST,
        "ERROR_ORDER_BY_FIELD_NOT_FOUND",
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
@pytest.mark.parametrize(
    "kind,found",
    [("next_row", HTTP_204_NO_CONTENT), ("calendar", (HTTP_200_OK, ["Cy"]))],
)
def test_search_ignores_hidden_field_values(hidden_salary_views, role, kind, found):
    s = hidden_salary_views

    def search(term):
        query = {"search": term, "search_mode": "compat"}
        if kind == "calendar":
            return s.names(role, kind, query)
        return s.next_row(role, "Cy", query)[0]

    assert search("120000") == search("zqxw")
    assert search("Cy") == found


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
@pytest.mark.parametrize(
    "kind,ordering",
    [
        ("grid", ViewSort),
        ("grid", ViewGroupBy),
        ("gallery", ViewSort),
        ("kanban", ViewSort),
        ("timeline", ViewSort),
    ],
)
def test_owner_ordering_on_hidden_field_not_applied(
    hidden_salary_views, role, kind, ordering
):
    s = hidden_salary_views
    ordering.objects.create(view=s.views[kind], field=s.salary, order="DESC")
    assert s.names(role, kind) == (HTTP_200_OK, ["Ada", "Cy", "Bo"])


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
def test_next_row_ignores_owner_ordering_on_hidden_field(hidden_salary_views, role):
    s = hidden_salary_views
    ViewSort.objects.create(view=s.views["grid"], field=s.salary, order="DESC")
    assert s.next_row(role, "Ada") == (HTTP_200_OK, "Cy")


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
@pytest.mark.parametrize(
    "owner_ordering,adhoc_param", [(ViewGroupBy, "order_by"), (ViewSort, "group_by")]
)
def test_adhoc_ordering_by_visible_field_with_owner_ordering_on_hidden_field(
    hidden_salary_views, role, owner_ordering, adhoc_param
):
    s = hidden_salary_views
    owner_ordering.objects.create(view=s.views["grid"], field=s.salary, order="DESC")
    assert s.names(role, "grid", {adhoc_param: s.name.db_column}) == (
        HTTP_200_OK,
        ["Ada", "Bo", "Cy"],
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize("role", ["VIEWER", "EDITOR"])
@pytest.mark.parametrize(
    "kind,expected",
    [
        (kind, ["Ada", "Cy"])
        for kind in ("grid", "gallery", "kanban", "calendar", "timeline")
    ]
    + [("totals", 2), ("group_by_data_totals", 2)],
)
def test_owner_filter_on_hidden_field_still_applies(
    enterprise_data_fixture, hidden_salary_views, role, kind, expected
):
    s = hidden_salary_views
    enterprise_data_fixture.create_view_filter(
        view=s.views.get(kind, s.views["grid"]),
        field=s.salary,
        type="higher_than",
        value="60000",
    )
    query = {f"filter__field_{s.name.id}__not_empty": ""}
    assert s.names(role, kind, query) == (HTTP_200_OK, expected)
