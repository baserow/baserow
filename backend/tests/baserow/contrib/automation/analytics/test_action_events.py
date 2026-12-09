import pytest

from baserow.contrib.automation.nodes.actions import (
    CreateAutomationNodeActionType,
    DeleteAutomationNodeActionType,
    DuplicateAutomationNodeActionType,
    MoveAutomationNodeActionType,
    ReplaceAutomationNodeActionType,
    UpdateAutomationNodeActionType,
)
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.workflows.actions import (
    CreateAutomationWorkflowActionType,
    DeleteAutomationWorkflowActionType,
    DuplicateAutomationWorkflowActionType,
    OrderAutomationWorkflowActionType,
    UpdateAutomationWorkflowActionType,
)

# What `capture_event_action_done` adds to every action event.
ACTION_KEYS = ["action_source", "user_email", "user_session", "workspace_id"]
NODE_KEYS = ["automation_id", "workflow_id", "node_id", "node_type", *ACTION_KEYS]
WORKFLOW_KEYS = ["automation_id", "workflow_id", *ACTION_KEYS]


@pytest.mark.django_db
def test_node_actions_send_ids_and_type(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    other = data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)

    with django_capture_on_commit_callbacks(execute=True):
        node = CreateAutomationNodeActionType.do(
            user,
            automation_node_type_registry.get("router"),
            workflow,
            dict(reference_node_id=other.id, position="south", output=""),
        )
        UpdateAutomationNodeActionType.do(user, node.id, {"label": "Secret"})
        DuplicateAutomationNodeActionType.do(user, node.id)
        MoveAutomationNodeActionType.do(user, node.id, trigger.id, "south", "")
        DeleteAutomationNodeActionType.do(user, node.id)

    # Every change in the side panel is an update, so it sends no event.
    assert posthog_events.named("update_automation_node") == []
    for event_name in [
        "create_automation_node",
        "duplicate_automation_node",
        "move_automation_node",
        "delete_automation_node",
    ]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(NODE_KEYS)
        assert event.distinct_id == user.id
        assert event.properties["automation_id"] == workflow.automation_id
        assert event.properties["workflow_id"] == workflow.id
        assert event.properties["node_id"] == node.id
        assert event.properties["node_type"] == "router"


@pytest.mark.django_db
def test_replace_node_sends_the_type_it_replaced(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    node = data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)

    with django_capture_on_commit_callbacks(execute=True):
        replaced = ReplaceAutomationNodeActionType.do(
            user, node.id, "local_baserow_update_row"
        )

    event = posthog_events.one("replace_automation_node")
    event.assert_property_keys([*NODE_KEYS, "original_node_type"])
    assert event.properties["workflow_id"] == workflow.id
    assert event.properties["node_id"] == replaced.id
    assert event.properties["node_type"] == "local_baserow_update_row"
    assert event.properties["original_node_type"] == "local_baserow_create_row"


@pytest.mark.django_db
def test_node_action_stored_before_workflow_id_still_loads(data_fixture):
    params = DeleteAutomationNodeActionType.Params(
        automation_id=1, automation_name="", node_id=2, node_type="router"
    )

    assert params.workflow_id is None
    assert DeleteAutomationNodeActionType.get_analytics_properties(params.__dict__) == {
        "automation_id": 1,
        "workflow_id": None,
        "node_id": 2,
        "node_type": "router",
    }


@pytest.mark.django_db
def test_workflow_actions_send_ids(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)

    with django_capture_on_commit_callbacks(execute=True):
        workflow = CreateAutomationWorkflowActionType.do(
            user, automation.id, {"name": "Secret"}
        )
        UpdateAutomationWorkflowActionType.do(user, workflow.id, {"name": "Hidden"})
        duplicate = DuplicateAutomationWorkflowActionType.do(user, workflow)
        OrderAutomationWorkflowActionType.do(
            user, automation.id, [duplicate.id, workflow.id]
        )
        DeleteAutomationWorkflowActionType.do(user, workflow.id)

    for event_name in [
        "create_automation_workflow",
        "update_automation_workflow",
        "delete_automation_workflow",
    ]:
        event = posthog_events.one(event_name)
        event.assert_property_keys(WORKFLOW_KEYS)
        assert event.distinct_id == user.id
        assert event.properties["automation_id"] == automation.id
        assert event.properties["workflow_id"] == workflow.id

    duplicated = posthog_events.one("duplicate_automation_workflow")
    duplicated.assert_property_keys(WORKFLOW_KEYS)
    assert duplicated.properties["workflow_id"] == duplicate.id

    ordered = posthog_events.one("order_automation_workflows")
    ordered.assert_property_keys(["automation_id", *ACTION_KEYS])
    assert ordered.properties["automation_id"] == automation.id
