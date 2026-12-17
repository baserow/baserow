import pytest

from baserow.contrib.builder.data_sources.actions import (
    CreateDataSourceActionType,
    DeleteDataSourceActionType,
    MoveDataSourceActionType,
    UpdateDataSourceActionType,
)
from baserow.contrib.builder.data_sources.handler import DataSourceHandler
from baserow.contrib.builder.domains.registries import domain_type_registry
from baserow.contrib.builder.domains.service import DomainService
from baserow.contrib.builder.elements.actions import (
    CreateElementActionType,
    DeleteElementActionType,
    DuplicateElementActionType,
    MoveElementActionType,
    UpdateElementActionType,
)
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.pages.actions import (
    CreatePageActionType,
    DeletePageActionType,
    DuplicatePageActionType,
    OrderPagesActionType,
    UpdatePageActionType,
)
from baserow.contrib.builder.workflow_actions.actions import (
    CreateBuilderWorkflowActionActionType,
    DeleteBuilderWorkflowActionActionType,
    OrderBuilderWorkflowActionsActionType,
    UpdateBuilderWorkflowActionActionType,
)
from baserow.contrib.builder.workflow_actions.models import BuilderWorkflowAction
from baserow.contrib.builder.workflow_actions.registries import (
    builder_workflow_action_type_registry,
)
from baserow.core.services.registries import service_type_registry

# What `capture_event_action_done` adds to every action event.
ACTION_KEYS = ["action_source", "user_email", "user_session", "workspace_id"]
ELEMENT_KEYS = ["builder_id", "page_id", "element_id", "element_type", *ACTION_KEYS]
PAGE_KEYS = ["builder_id", "page_id", *ACTION_KEYS]
DATA_SOURCE_KEYS = [
    "builder_id",
    "page_id",
    "data_source_id",
    "service_type",
    *ACTION_KEYS,
]
WORKFLOW_ACTION_KEYS = [
    "builder_id",
    "page_id",
    "workflow_action_id",
    "workflow_action_type",
    "event",
    *ACTION_KEYS,
]


@pytest.mark.django_db
def test_element_actions_send_ids_and_type(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    other = data_fixture.create_builder_heading_element(page=page)

    with django_capture_on_commit_callbacks(execute=True):
        element = CreateElementActionType.do(
            user, element_type_registry.get("heading"), page, {}
        )
        DuplicateElementActionType.do(user, element)
        MoveElementActionType.do(user, element, page, "", other.id, "south")
        DeleteElementActionType.do(user, element)

    for event_name in [
        "create_element",
        "duplicate_element",
        "move_element",
        "delete_element",
    ]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(ELEMENT_KEYS)
        assert event.distinct_id == user.id
        assert event.properties["builder_id"] == page.builder_id
        assert event.properties["page_id"] == page.id
        assert event.properties["element_id"] == element.id
        assert event.properties["element_type"] == "heading"


@pytest.mark.django_db
def test_update_element_sends_no_event(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    element = data_fixture.create_builder_heading_element(user=user)

    with django_capture_on_commit_callbacks(execute=True):
        UpdateElementActionType.do(user, element, {"level": 2})

    assert posthog_events.named("update_element") == []


@pytest.mark.django_db
def test_page_actions_send_ids(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)

    with django_capture_on_commit_callbacks(execute=True):
        page = CreatePageActionType.do(user, builder, "Secret name", "/secret")
        UpdatePageActionType.do(user, page, name="Other secret")
        clone = DuplicatePageActionType.do(user, page)
        OrderPagesActionType.do(user, builder, [clone.id, page.id])
        DeletePageActionType.do(user, page)

    for event_name, page_id in [
        ("create_page", page.id),
        ("update_page", page.id),
        ("duplicate_page", clone.id),
        ("delete_page", page.id),
    ]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(PAGE_KEYS)
        assert event.properties["builder_id"] == builder.id
        assert event.properties["page_id"] == page_id

    event = posthog_events.one("order_pages")
    event.assert_property_keys(["builder_id", *ACTION_KEYS])
    assert event.properties["builder_id"] == builder.id


@pytest.mark.django_db
def test_data_source_actions_send_ids_and_service_type(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    get_row = service_type_registry.get("local_baserow_get_row")
    list_rows = service_type_registry.get("local_baserow_list_rows")

    with django_capture_on_commit_callbacks(execute=True):
        data_source = CreateDataSourceActionType.do(user, page, service_type=get_row)
        other = CreateDataSourceActionType.do(user, page, service_type=get_row)
        UpdateDataSourceActionType.do(
            user, data_source, service_type=get_row, name="Secret name"
        )
    # Each request changes the data source in its own transaction.
    with django_capture_on_commit_callbacks(execute=True):
        UpdateDataSourceActionType.do(
            user, data_source, service_type=get_row, new_service_type=list_rows
        )
    data_source = DataSourceHandler().get_data_source(data_source.id)
    with django_capture_on_commit_callbacks(execute=True):
        MoveDataSourceActionType.do(user, data_source)
        DeleteDataSourceActionType.do(user, other)

    events = posthog_events.named("create_data_source")
    assert len(events) == 2
    updates = posthog_events.named("update_data_source")
    assert [event.properties["service_type"] for event in updates] == [
        "local_baserow_get_row",
        "local_baserow_list_rows",
    ]
    for event in [
        *events,
        *updates,
        posthog_events.one("move_data_source"),
        posthog_events.one("delete_data_source"),
    ]:
        event.assert_property_keys(DATA_SOURCE_KEYS)
        assert event.properties["builder_id"] == page.builder_id
        assert event.properties["page_id"] == page.id
    assert (
        posthog_events.one("move_data_source").properties["service_type"]
        == "local_baserow_list_rows"
    )
    delete = posthog_events.one("delete_data_source")
    assert delete.properties["data_source_id"] == other.id
    assert delete.properties["service_type"] == "local_baserow_get_row"


@pytest.mark.django_db
def test_workflow_action_actions_send_ids_type_and_event(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    notification = builder_workflow_action_type_registry.get("notification")

    with django_capture_on_commit_callbacks(execute=True):
        workflow_action = CreateBuilderWorkflowActionActionType.do(
            user, notification, page, element=element, event="click"
        )
        UpdateBuilderWorkflowActionActionType.do(user, workflow_action, title="'x'")
        OrderBuilderWorkflowActionsActionType.do(
            user, page, [workflow_action.id], element=element
        )
        DeleteBuilderWorkflowActionActionType.do(user, workflow_action)

    for event_name in [
        "create_builder_workflow_action",
        "update_builder_workflow_action",
        "delete_builder_workflow_action",
    ]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(WORKFLOW_ACTION_KEYS)
        assert event.properties["workflow_action_id"] == workflow_action.id
        assert event.properties["workflow_action_type"] == "notification"
        assert event.properties["event"] == "click"

    event = posthog_events.one("order_builder_workflow_actions")
    event.assert_property_keys(["builder_id", "page_id", *ACTION_KEYS])


def test_event_type_drops_the_uid_of_a_dynamic_event():
    assert BuilderWorkflowAction.get_event_type("click") == "click"
    assert BuilderWorkflowAction.get_event_type("after_login") == "after_login"
    assert BuilderWorkflowAction.get_event_type("a1b2-c3_click") == "click"


@pytest.mark.django_db
def test_domain_created_sends_its_type_without_its_name(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)

    with django_capture_on_commit_callbacks(execute=True):
        DomainService().create_domain(
            user,
            domain_type_registry.get("custom"),
            builder,
            domain_name="secret.example.com",
        )

    event = posthog_events.one("builder_domain_created")
    event.assert_property_keys(
        [
            "builder_id",
            "domain_type",
            "application_id",
            "application_type",
            "workspace_id",
            "user_email",
        ]
    )
    assert event.has_person
    assert event.distinct_id == user.id
    assert event.properties["domain_type"] == "custom"
    assert event.properties["workspace_id"] == builder.workspace_id
