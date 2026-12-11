import pytest

from baserow.contrib.dashboard.actions import UpdateDashboardSharingActionType
from baserow.contrib.dashboard.data_sources.actions import (
    UpdateDashboardDataSourceActionType,
)
from baserow.contrib.dashboard.models import Dashboard
from baserow.contrib.dashboard.widgets.actions import (
    CreateWidgetActionType,
    DeleteWidgetActionType,
    UpdateWidgetActionType,
)
from baserow.contrib.dashboard.widgets.service import WidgetService
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowAggregateRowsUserServiceType,
)
from baserow.core.action.handler import ActionHandler
from baserow.core.action.models import Action
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.services.registries import service_type_registry

# What `capture_event_action_done` adds to every action event.
ACTION_KEYS = ["action_source", "user_email", "user_session", "workspace_id"]
WIDGET_KEYS = ["dashboard_id", "widget_id", "widget_type", *ACTION_KEYS]


@pytest.mark.django_db
def test_widget_actions_send_ids_and_type(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    dashboard = data_fixture.create_dashboard_application(user=user)

    with django_capture_on_commit_callbacks(execute=True):
        widget = CreateWidgetActionType.do(
            user, dashboard.id, "summary", {"title": "Secret title"}
        )
        UpdateWidgetActionType.do(
            user, widget.id, "summary", {"title": "Other secret title"}
        )
        DeleteWidgetActionType.do(user, widget.id)

    # Silenced: it's sent for every change saved in the side panel.
    assert posthog_events.named("update_widget") == []
    for event_name in ["create_widget", "delete_widget"]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(WIDGET_KEYS)
        assert event.distinct_id == user.id
        assert event.properties["dashboard_id"] == dashboard.id
        assert event.properties["widget_id"] == widget.id
        assert event.properties["widget_type"] == "summary"
        assert "secret" not in str(event.properties).lower()


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_delete_widget_stored_without_its_type_still_undoes(data_fixture):
    session_id = "session-id"
    user = data_fixture.create_user(session_id=session_id)
    dashboard = data_fixture.create_dashboard_application(user=user)
    widget = WidgetService().create_widget(user, "summary", dashboard.id, title="W")

    DeleteWidgetActionType.do(user, widget.id)
    # As stored before `widget_type` was recorded.
    action = Action.objects.get(type=DeleteWidgetActionType.type)
    del action.params["widget_type"]
    action.save()

    actions = ActionHandler.undo(
        user, [ApplicationActionScopeType.value(dashboard.id)], session_id
    )

    assert actions and not actions[0].error
    widget.refresh_from_db()
    assert widget.trashed is False


@pytest.mark.django_db
def test_update_data_source_sends_its_service_type(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    field = data_fixture.create_number_field(table=table)
    dashboard = data_fixture.create_dashboard_application(workspace=workspace)
    widget = CreateWidgetActionType.do(user, dashboard.id, "summary", {"title": "W"})
    service_type = service_type_registry.get(
        LocalBaserowAggregateRowsUserServiceType.type
    )

    with django_capture_on_commit_callbacks(execute=True):
        UpdateDashboardDataSourceActionType.do(
            user,
            widget.data_source.id,
            service_type,
            {"table_id": table.id, "field_id": field.id, "aggregation_type": "sum"},
        )

    event = posthog_events.one("update_dashboard_data_source")
    event.assert_property_keys(
        ["dashboard_id", "data_source_id", "service_type", *ACTION_KEYS]
    )
    assert event.properties["data_source_id"] == widget.data_source.id
    assert event.properties["service_type"] == "local_baserow_aggregate_rows"


@pytest.mark.django_db
def test_update_sharing_sends_the_state_never_the_password_or_slug(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    dashboard = data_fixture.create_dashboard_application(user=user)
    password_hash = Dashboard.make_password("secret-password")

    with django_capture_on_commit_callbacks(execute=True):
        UpdateDashboardSharingActionType.do(
            user, dashboard.id, public=True, public_password=password_hash
        )
        UpdateDashboardSharingActionType.do(user, dashboard.id, show_logo=False)
        UpdateDashboardSharingActionType.do(
            user, dashboard.id, public=False, public_password=""
        )

    events = posthog_events.named("update_dashboard_sharing")
    assert [
        (e.properties["is_public"], e.properties["is_password_protected"])
        for e in events
    ] == [(True, True), (True, True), (False, False)]
    for event in events:
        event.assert_property_keys(
            ["dashboard_id", "is_public", "is_password_protected", *ACTION_KEYS]
        )
        assert password_hash not in str(event.properties)
        assert dashboard.slug not in str(event.properties)
