import re
from unittest.mock import patch

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

import pytest

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.automation.nodes.exceptions import (
    AutomationNodeDoesNotExist,
    AutomationNodeMissingOutput,
    AutomationNodeNotMovable,
)
from baserow.contrib.automation.nodes.models import (
    AutomationNode,
    LocalBaserowCreateRowActionNode,
)
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.nodes.service import AutomationNodeService
from baserow.contrib.automation.nodes.trash_types import AutomationNodeTrashableItemType
from baserow.contrib.automation.workflows.constants import WORKFLOW_DIRTY_CACHE_KEY
from baserow.core.cache import global_cache
from baserow.core.exceptions import UserNotInWorkspace
from baserow.core.graph.exceptions import GraphPointReferencePointInvalid
from baserow.core.trash.handler import TrashHandler
from baserow.test_utils.fixtures import Fixtures

SERVICE_PATH = "baserow.contrib.automation.nodes.service"


@patch(f"{SERVICE_PATH}.automation_node_created")
@pytest.mark.django_db
def test_create_node(mocked_signal, data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    node_type = automation_node_type_registry.get("local_baserow_create_row")

    service = AutomationNodeService()
    node = service.create_node(
        user,
        node_type,
        workflow,
        reference_node_id=workflow.get_trigger().id,
        position="south",
        output="",
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_create_row": {},
            "local_baserow_rows_created": {"next": {"": ["local_baserow_create_row"]}},
        }
    )

    assert isinstance(node, LocalBaserowCreateRowActionNode)

    mocked_signal.send.assert_called_once_with(service, node=node, user=user)


@patch(f"{SERVICE_PATH}.automation_node_created")
@pytest.mark.django_db
def test_create_node_as_child(mocked_signal, data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    iterator = data_fixture.create_core_iterator_action_node(workflow=workflow)
    node_type = automation_node_type_registry.get("local_baserow_create_row")

    service = AutomationNodeService()
    node = service.create_node(
        user,
        node_type,
        workflow,
        reference_node_id=iterator.id,
        position="child",
        output="",
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_create_row": {},
            "iterator": {"children": {"": ["local_baserow_create_row"]}},
            "local_baserow_rows_created": {"next": {"": ["iterator"]}},
        }
    )

    assert isinstance(node, LocalBaserowCreateRowActionNode)
    mocked_signal.send.assert_called_once_with(service, node=node, user=user)


@pytest.mark.django_db
def test_create_node_as_child_not_in_container(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    create_row = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow
    )

    node_type = automation_node_type_registry.get("local_baserow_create_row")

    service = AutomationNodeService()

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        service.create_node(
            user,
            node_type,
            workflow,
            reference_node_id=create_row.id,
            position="child",
            output="",
        )

    assert exc.value.args[0] == f"The reference node {create_row.id} can't have child"


@pytest.mark.django_db
def test_create_node_reference_node_invalid(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    workflow_b = data_fixture.create_automation_workflow(user)
    node1_b = workflow_b.get_trigger()
    node2_b = data_fixture.create_automation_node(workflow=workflow_b)

    node_type = automation_node_type_registry.get("local_baserow_create_row")

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        AutomationNodeService().create_node(
            user,
            node_type,
            workflow=workflow,
            reference_node_id=node2_b.id,
            position="south",
            output="",
        )

    assert exc.value.args[0] == f"The reference node {node2_b.id} doesn't exist"


@pytest.mark.django_db
def test_create_node_permission_error(data_fixture: Fixtures):
    workflow = data_fixture.create_automation_workflow()
    node_type = automation_node_type_registry.get("local_baserow_create_row")
    another_user = data_fixture.create_user()

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().create_node(another_user, node_type, workflow)

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to workspace "
        f"{workflow.automation.workspace}."
    )


@pytest.mark.django_db
def test_create_node_rejects_integration_from_another_application(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    other_integration = data_fixture.create_local_baserow_integration(user=user)

    with pytest.raises(RequestBodyValidationException) as exc:
        AutomationNodeService().create_node(
            user,
            automation_node_type_registry.get("local_baserow_create_row"),
            workflow,
            reference_node_id=workflow.get_trigger().id,
            position="south",
            output="",
            service={"integration_id": other_integration.id},
        )

    # Answered like an integration that doesn't exist.
    assert exc.value.detail["detail"]["integration_id"][0]["detail"] == (
        f"The integration with ID {other_integration.id} does not exist."
    )


@pytest.mark.django_db
def test_create_node_rejects_trashed_integration_from_another_application(
    data_fixture,
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    other_user = data_fixture.create_user()
    other_automation = data_fixture.create_automation_application(user=other_user)
    other_integration = data_fixture.create_local_baserow_integration(
        application=other_automation, authorized_user=other_user
    )
    TrashHandler.trash(
        other_user, other_automation.workspace, other_automation, other_integration
    )

    with pytest.raises(RequestBodyValidationException) as exc:
        AutomationNodeService().create_node(
            user,
            automation_node_type_registry.get("local_baserow_create_row"),
            workflow,
            reference_node_id=workflow.get_trigger().id,
            position="south",
            output="",
            service={"integration_id": other_integration.id},
        )

    # Answered like an integration that doesn't exist.
    assert exc.value.detail["detail"]["integration_id"][0]["detail"] == (
        f"The integration with ID {other_integration.id} does not exist."
    )


def _create_row_node(user, workflow, **kwargs):
    node = AutomationNodeService().create_node(
        user,
        automation_node_type_registry.get("local_baserow_create_row"),
        workflow,
        reference_node_id=workflow.get_trigger().id,
        position="south",
        output="",
        **kwargs,
    )
    node.service.refresh_from_db()
    return node


@pytest.mark.django_db
@pytest.mark.parametrize("owned_by_the_workspace", [False, True])
def test_create_node_preselects_the_only_usable_integration(
    data_fixture, owned_by_the_workspace
):
    user = data_fixture.create_user()
    # The manual trigger has no integration, so the automation starts with none.
    workflow = data_fixture.create_automation_workflow(user, trigger_type="manual")
    automation = workflow.automation
    shared_application = data_fixture.create_shared_application(
        workspace=automation.workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application if owned_by_the_workspace else automation,
        authorized_user=user,
    )
    # Not counted: another type, another application's integration and the
    # workspace integration of another workspace.
    data_fixture.create_smtp_integration(application=shared_application)
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_builder_application(
            workspace=automation.workspace
        ),
        authorized_user=user,
    )
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(user=user),
        authorized_user=user,
    )

    node = _create_row_node(user, workflow)

    assert node.service.integration_id == integration.id


@pytest.mark.django_db
def test_create_node_preselects_the_automation_integration_before_the_workspace_one(
    data_fixture,
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user, trigger_type="manual")
    automation = workflow.automation
    own = data_fixture.create_local_baserow_integration(
        application=automation, authorized_user=user
    )
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(
            workspace=automation.workspace
        ),
        authorized_user=user,
    )

    node = _create_row_node(user, workflow)

    assert node.service.integration_id == own.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "own_count,workspace_count",
    [
        pytest.param(2, 1, id="several_of_the_automation"),
        pytest.param(0, 2, id="several_of_the_workspace"),
    ],
)
def test_create_node_preselects_no_integration_when_several_are_candidates(
    data_fixture, own_count, workspace_count
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user, trigger_type="manual")
    automation = workflow.automation
    shared_application = data_fixture.create_shared_application(
        workspace=automation.workspace
    )
    for _ in range(own_count):
        data_fixture.create_local_baserow_integration(
            application=automation, authorized_user=user
        )
    for _ in range(workspace_count):
        data_fixture.create_local_baserow_integration(
            application=shared_application, authorized_user=user
        )

    node = _create_row_node(user, workflow)

    assert node.service.integration_id is None


@pytest.mark.django_db
def test_get_node(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    node_instance = AutomationNodeService().get_node(user, node.id)

    assert node_instance.specific == node


@pytest.mark.django_db
def test_get_node_invalid_node_id(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()

    with pytest.raises(AutomationNodeDoesNotExist) as e:
        AutomationNodeService().get_node(user, 100)

    assert str(e.value) == "The node 100 does not exist."


@pytest.mark.django_db
def test_get_node_permission_error(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    another_user, _ = data_fixture.create_user_and_token()
    node = data_fixture.create_automation_node(user=user)

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().get_node(another_user, node.id)

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to "
        f"workspace {node.workflow.automation.workspace}."
    )


@pytest.mark.django_db
def test_get_nodes(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    node = data_fixture.create_automation_node(user=user, workflow=workflow)
    assert AutomationNodeService().get_nodes(user, workflow) == [trigger, node.specific]


@pytest.mark.django_db
def test_get_nodes_only_queries_the_workflow_nodes(data_fixture: Fixtures):
    # Regression test: the RBAC base queryset used to span every automation node of
    # the instance, and a truthiness check in the handler loaded all of them. The
    # handler side is covered in test_node_handler.py.
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    data_fixture.create_automation_node(workflow=workflow)
    other_workflow = data_fixture.create_automation_workflow()
    data_fixture.create_automation_node(workflow=other_workflow)

    with CaptureQueriesContext(connection) as ctx:
        nodes = AutomationNodeService().get_nodes(user, workflow)

    assert {node.workflow_id for node in nodes} == {workflow.id}
    node_queries = [
        q["sql"]
        for q in ctx.captured_queries
        if 'FROM "automation_automationnode"' in q["sql"]
    ]
    scoped = re.compile(
        rf'"automation_automationnode"\."workflow_id" = {workflow.id}\b'
    )
    assert node_queries
    assert all(scoped.search(sql) for sql in node_queries), node_queries


@pytest.mark.django_db
def test_get_nodes_permission_error(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    another_user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().get_nodes(another_user, workflow)

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to "
        f"workspace {workflow.automation.workspace}."
    )


@patch(f"{SERVICE_PATH}.automation_node_updated")
@pytest.mark.django_db
def test_update_node(mocked_signal, data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    service = AutomationNodeService()
    updated_node = service.update_node(user, node.id, label="foo")

    node.refresh_from_db()
    assert node.label == "foo"

    mocked_signal.send.assert_called_once_with(
        service, user=user, node=updated_node.node
    )


@pytest.mark.django_db
def test_update_node_invalid_node_id(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()

    with pytest.raises(AutomationNodeDoesNotExist) as e:
        AutomationNodeService().update_node(user, 100, label="foo")

    assert str(e.value) == "The node 100 does not exist."


@pytest.mark.django_db
def test_update_node_permission_error(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    another_user, _ = data_fixture.create_user_and_token()
    node = data_fixture.create_automation_node(user=user)

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().update_node(another_user, node.id, label="foo")

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to "
        f"workspace {node.workflow.automation.workspace}."
    )


@patch(f"{SERVICE_PATH}.automation_node_deleted")
@pytest.mark.django_db
def test_delete_node(mocked_signal, data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    service = AutomationNodeService()
    service.delete_node(user, node.id)
    node.refresh_from_db()
    assert node.trashed

    mocked_signal.send.assert_called_once_with(
        service, workflow=node.workflow, node_id=node.id, user=user
    )

    trash_entry = TrashHandler.get_trash_entry(
        AutomationNodeTrashableItemType.type,
        node.id,
    )
    assert not trash_entry.managed


@pytest.mark.django_db
def test_delete_node_invalid_node_id(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()

    with pytest.raises(AutomationNodeDoesNotExist) as e:
        AutomationNodeService().delete_node(user, 100)

    assert str(e.value) == "The node 100 does not exist."


@pytest.mark.django_db
def test_delete_node_permission_error(data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    another_user, _ = data_fixture.create_user_and_token()
    node = data_fixture.create_automation_node(user=user)

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().delete_node(another_user, node.id)

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to "
        f"workspace {node.workflow.automation.workspace}."
    )


@patch(f"{SERVICE_PATH}.automation_node_created")
@pytest.mark.django_db
def test_duplicate_node(mocked_signal, data_fixture: Fixtures):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(workflow=workflow, label="test")

    service = AutomationNodeService()
    duplicated_node = service.duplicate_node(user, node.id)

    assert duplicated_node == workflow.automation_workflow_nodes.all()[2].specific

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["test"]}},
            "test": {"next": {"": ["test-"]}},
            "test-": {},
        }
    )

    assert duplicated_node.label == "test"

    mocked_signal.send.assert_called_once_with(service, node=duplicated_node, user=user)


@pytest.mark.django_db
def test_duplicate_node_permission_error(data_fixture: Fixtures):
    user = data_fixture.create_user()
    another_user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    with pytest.raises(UserNotInWorkspace) as e:
        AutomationNodeService().duplicate_node(another_user, node.id)

    assert str(e.value) == (
        f"User {another_user.email} doesn't belong to "
        f"workspace {workflow.automation.workspace}."
    )


@pytest.mark.django_db
def test_replace_simple_node(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    original_node = data_fixture.create_automation_node(workflow=workflow)

    node_type = automation_node_type_registry.get("local_baserow_update_row")

    replace_result = AutomationNodeService().replace_node(
        user, original_node.id, node_type.type
    )

    original_node.refresh_from_db()
    assert original_node.trashed

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["local_baserow_update_row"]}},
            "local_baserow_update_row": {},
        }
    )

    replace_result.node.id != original_node.id
    replace_result.original_node_type == original_node.get_type().type
    replace_result.original_node_id == original_node.id


@pytest.mark.django_db
def test_replace_trigger_node_updates_root(data_fixture: Fixtures):
    # Replacing the trigger replaces the workflow's root node. This exercises the
    # graph handler's `replace()` on the root, which keys off `reference is None`
    # (the root is reported by get_position as `(None, "north", "")`).
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    action = data_fixture.create_automation_node(workflow=workflow)

    new_type = automation_node_type_registry.get("local_baserow_rows_updated")
    replace_result = AutomationNodeService().replace_node(
        user, trigger.id, new_type.type
    )

    trigger.refresh_from_db()
    assert trigger.trashed

    # The new trigger is the workflow's root and still chains to the action.
    workflow.assert_reference(
        {
            "0": "local_baserow_rows_updated",
            "local_baserow_rows_updated": {"next": {"": ["local_baserow_create_row"]}},
            "local_baserow_create_row": {},
        }
    )
    assert workflow.get_graph().graph["0"] == replace_result.node.id
    assert workflow.get_trigger().id == replace_result.node.id


@pytest.mark.django_db
def test_replace_node_in_first(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    first_node = data_fixture.create_automation_node(workflow=workflow)
    second_node = data_fixture.create_automation_node(workflow=workflow)
    last_node = data_fixture.create_automation_node(
        workflow=workflow,
    )

    node_type = automation_node_type_registry.get("local_baserow_update_row")

    service = AutomationNodeService()
    replace_result = service.replace_node(user, first_node.id, node_type.type)

    assert workflow.automation_workflow_nodes.count() == 4

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["local_baserow_update_row"]}},
            "local_baserow_update_row": {"next": {"": ["local_baserow_create_row"]}},
            "local_baserow_create_row": {"next": {"": ["local_baserow_create_row-"]}},
            "local_baserow_create_row-": {},
        }
    )


@pytest.mark.django_db
def test_replace_node_in_middle(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    first_node = data_fixture.create_automation_node(workflow=workflow, label="first")
    node_to_replace = data_fixture.create_automation_node(workflow=workflow)
    last_node = data_fixture.create_automation_node(workflow=workflow, label="last")

    node_type = automation_node_type_registry.get("local_baserow_update_row")

    replace_result = AutomationNodeService().replace_node(
        user, node_to_replace.id, node_type.type
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["first"]}},
            "first": {"next": {"": ["local_baserow_update_row"]}},
            "local_baserow_update_row": {"next": {"": ["last"]}},
            "last": {},
        }
    )

    assert workflow.automation_workflow_nodes.count() == 4


@pytest.mark.django_db
def test_replace_node_in_last(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    first_node = data_fixture.create_automation_node(workflow=workflow)
    second_node = data_fixture.create_automation_node(workflow=workflow)
    last_node = data_fixture.create_automation_node(workflow=workflow)

    node_type = automation_node_type_registry.get("local_baserow_update_row")

    replace_result = AutomationNodeService().replace_node(
        user, last_node.id, node_type.type
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["local_baserow_create_row"]}},
            "local_baserow_create_row": {"next": {"": ["local_baserow_create_row-"]}},
            "local_baserow_create_row-": {"next": {"": ["local_baserow_update_row"]}},
            "local_baserow_update_row": {},
        }
    )

    assert workflow.automation_workflow_nodes.count() == 4


@pytest.mark.django_db
def test_move_fixed_node_throws_exception(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    action1 = data_fixture.create_automation_node(workflow=workflow)

    with pytest.raises(AutomationNodeNotMovable) as exc:
        AutomationNodeService().move_node(user, trigger.id, action1.id, "south", "")

    assert exc.value.args[0] == "Trigger nodes cannot be moved."


@pytest.mark.django_db
def test_move_simple_node(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    # <-- to here
    action2 = data_fixture.create_automation_node(workflow=workflow, label="action2")
    action3 = data_fixture.create_automation_node(
        workflow=workflow, label="action3"
    )  # <- from here
    action4 = data_fixture.create_automation_node(workflow=workflow, label="action4")

    # move `action3` to be after `trigger`
    move_result = AutomationNodeService().move_node(
        user, action3.id, reference_node_id=action1.id, position="south", output=""
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "action1": {"next": {"": ["action3"]}},
            "action3": {"next": {"": ["action2"]}},
            "action2": {"next": {"": ["action4"]}},
            "action4": {},
            "local_baserow_rows_created": {"next": {"": ["action1"]}},
        }
    )

    # The node we're trying to move is `action3`
    assert move_result.node == action3
    assert move_result.previous_reference_node == action2
    assert move_result.previous_position == "south"
    assert move_result.previous_output == ""


@pytest.mark.django_db
def test_move_node_to_edge_above_existing_output(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    core_router_with_edges = data_fixture.create_core_router_action_node_with_edges(
        workflow=workflow,
        reference_node=workflow.get_trigger(),
    )
    router = core_router_with_edges.router
    edge1 = core_router_with_edges.edge1
    # <- to here
    edge1_output = core_router_with_edges.edge1_output
    edge2 = core_router_with_edges.edge2
    edge2_output = core_router_with_edges.edge2_output  # <- from here
    fallback_output_node = core_router_with_edges.fallback_output_node

    # move `edge2_output` to be *above* `edge1_output` inside `edge1`
    move_result = AutomationNodeService().move_node(
        user,
        edge2_output.id,
        reference_node_id=router.id,
        position="south",
        output=str(edge1.uid),
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["router"]}},
            "router": {
                "next": {
                    "Do this": ["output edge 2"],
                    "Default": ["fallback node"],
                }
            },
            "output edge 2": {"next": {"": ["output edge 1"]}},
            "output edge 1": {},
            "fallback node": {},
        }
    )

    assert move_result.node == edge2_output
    assert move_result.previous_reference_node == router
    assert move_result.previous_position == "south"
    assert move_result.previous_output == str(edge2.uid)


@pytest.mark.django_db
def test_move_node_in_container(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    iterator = data_fixture.create_core_iterator_action_node(
        workflow=workflow
    )  # <-inside here
    action2 = data_fixture.create_automation_node(workflow=workflow, label="action2")
    action3 = data_fixture.create_automation_node(
        workflow=workflow, label="action3"
    )  # <- from here
    action4 = data_fixture.create_automation_node(workflow=workflow, label="action4")

    # move `action3` to be the first child of iterator
    move_result = AutomationNodeService().move_node(
        user, action3.id, reference_node_id=iterator.id, position="child", output=""
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["action1"]}},
            "action1": {"next": {"": ["iterator"]}},
            "iterator": {"children": {"": ["action3"]}, "next": {"": ["action2"]}},
            "action3": {},
            "action2": {"next": {"": ["action4"]}},
            "action4": {},
        }
    )

    # The node we're trying to move is `action3`
    assert move_result.node == action3
    assert move_result.previous_reference_node == action2
    assert move_result.previous_position == "south"
    assert move_result.previous_output == ""


@pytest.mark.django_db
def test_move_node_outside_of_container(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    iterator = data_fixture.create_core_iterator_action_node(workflow=workflow)
    action2 = data_fixture.create_automation_node(
        workflow=workflow, label="action2", reference_node=iterator, position="child"
    )  # <- from here
    action3 = data_fixture.create_automation_node(workflow=workflow, label="action3")
    # <- to here
    action4 = data_fixture.create_automation_node(workflow=workflow, label="action4")

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["action1"]}},
            "action1": {"next": {"": ["iterator"]}},
            "iterator": {"children": {"": ["action2"]}, "next": {"": ["action3"]}},
            "action2": {},
            "action3": {"next": {"": ["action4"]}},
            "action4": {},
        }
    )

    # move `action3` to be the first child of iterator
    move_result = AutomationNodeService().move_node(
        user, action2.id, reference_node_id=action3.id, position="south", output=""
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["action1"]}},
            "action1": {"next": {"": ["iterator"]}},
            "iterator": {"next": {"": ["action3"]}},
            "action2": {"next": {"": ["action4"]}},
            "action3": {"next": {"": ["action2"]}},
            "action4": {},
        }
    )

    # The node we're trying to move is `action3`
    assert move_result.node == action2
    assert move_result.previous_reference_node == iterator
    assert move_result.previous_position == "child"
    assert move_result.previous_output == ""


@pytest.mark.django_db
def test_move_container_after_itself(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    iterator = data_fixture.create_core_iterator_action_node(workflow=workflow)
    action2 = data_fixture.create_automation_node(workflow=workflow, label="action2")
    action3 = data_fixture.create_automation_node(workflow=workflow, label="action3")
    action4 = data_fixture.create_automation_node(workflow=workflow, label="action4")

    # move `action3` to be the first child of iterator
    move_result = AutomationNodeService().move_node(
        user, iterator.id, reference_node_id=action4.id, position="south", output=""
    )

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["action1"]}},
            "action1": {"next": {"": ["action2"]}},
            "action2": {"next": {"": ["action3"]}},
            "action3": {"next": {"": ["action4"]}},
            "action4": {"next": {"": ["iterator"]}},
            "iterator": {},
        }
    )


@pytest.mark.django_db
def test_move_container_inside_itself_should_fail(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    iterator = data_fixture.create_core_iterator_action_node(workflow=workflow)
    iterator2 = data_fixture.create_core_iterator_action_node(
        workflow=workflow, reference_node=iterator, position="child"
    )
    action2 = data_fixture.create_automation_node(
        workflow=workflow, label="action2", reference_node=iterator2, position="child"
    )
    action3 = data_fixture.create_automation_node(
        workflow=workflow, label="action3", reference_node=action2, position="south"
    )
    action4 = data_fixture.create_automation_node(
        workflow=workflow, label="action4", reference_node=iterator2, position="south"
    )

    with pytest.raises(AutomationNodeNotMovable) as exc:
        AutomationNodeService().move_node(
            user, iterator.id, reference_node_id=action3.id, position="south", output=""
        )

    assert exc.value.args[0] == "A container node cannot be moved inside itself"

    with pytest.raises(AutomationNodeNotMovable) as exc:
        AutomationNodeService().move_node(
            user,
            iterator.id,
            reference_node_id=iterator2.id,
            position="south",
            output="",
        )

    assert exc.value.args[0] == "A container node cannot be moved inside itself"

    with pytest.raises(AutomationNodeNotMovable) as exc:
        AutomationNodeService().move_node(
            user,
            iterator.id,
            reference_node_id=iterator2.id,
            position="child",
            output="",
        )

    assert exc.value.args[0] == "A container node cannot be moved inside itself"


@pytest.mark.django_db
def test_move_node_invalid_reference_node(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    action1 = data_fixture.create_automation_node(workflow=workflow, label="action1")

    action2 = data_fixture.create_automation_node(workflow=workflow, label="action2")
    action3 = data_fixture.create_automation_node(workflow=workflow, label="action3")
    action4 = data_fixture.create_automation_node(workflow=workflow, label="action4")

    workflow_b = data_fixture.create_automation_workflow(user)
    node1_b = workflow_b.get_trigger()

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        AutomationNodeService().move_node(
            user, action3.id, reference_node_id=99999999, position="south", output=""
        )

    assert exc.value.args[0] == "The reference node 99999999 doesn't exist"

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        AutomationNodeService().move_node(
            user, action3.id, reference_node_id=action3.id, position="south", output=""
        )

    assert (
        exc.value.args[0] == "The reference node and the moved node must be different"
    )

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        AutomationNodeService().move_node(
            user, action3.id, reference_node_id=node1_b.id, position="south", output=""
        )

    assert exc.value.args[0] == f"The reference node {node1_b.id} doesn't exist"

    with pytest.raises(GraphPointReferencePointInvalid) as exc:
        AutomationNodeService().move_node(
            user, action3.id, reference_node_id=action2.id, position="child", output=""
        )

    assert exc.value.args[0] == f"The reference node {action2.id} can't have child"


@pytest.mark.django_db
def test_update_node_updates_workflow_dirty_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    When a node is updated, the workflow's dirty cache flag should be set
    so that the test clone knows to create a new clone instead of
    reusing the last one.
    """

    user = data_fixture.create_user()
    node = data_fixture.create_automation_node(user=user)

    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(node.workflow.id)

    assert global_cache.get(cache_key, default=False) is False

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeService().update_node(user, node.id, label="foo label")

    assert global_cache.get(cache_key, default=True) is True


@pytest.mark.django_db
def test_move_node_updates_workflow_dirty_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    When a node is moved, the workflow's dirty cache flag should be set so that the
    next test run creates a fresh clone instead of reusing a stale one. Otherwise a
    test run would dispatch the pre-move graph (e.g. a "Go to node" whose destination
    has since changed), surfacing errors that no longer reflect the workflow.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    node_a = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, reference_node=trigger, position="south"
    )
    node_b = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, reference_node=node_a, position="south"
    )

    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)
    assert global_cache.get(cache_key, default=False) is False

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeService().move_node(
            user,
            node_b.id,
            reference_node_id=trigger.id,
            position="south",
            output="",
        )

    assert global_cache.get(cache_key, default=True) is True


@pytest.mark.django_db
def test_update_node_rejects_integration_from_another_application(data_fixture):
    user = data_fixture.create_user()
    node = data_fixture.create_local_baserow_create_row_action_node(user=user)
    other_integration = data_fixture.create_local_baserow_integration(user=user)

    with pytest.raises(RequestBodyValidationException) as exc:
        AutomationNodeService().update_node(
            user,
            node.id,
            service={"integration_id": other_integration.id},
        )

    # Answered like an integration that doesn't exist.
    assert exc.value.detail["detail"]["integration_id"][0]["detail"] == (
        f"The integration with ID {other_integration.id} does not exist."
    )


@pytest.mark.django_db
def test_update_node_accepts_a_workspace_integration(data_fixture):
    user = data_fixture.create_user()
    node = data_fixture.create_local_baserow_create_row_action_node(user=user)
    workspace_integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(
            workspace=node.workflow.automation.workspace
        ),
        authorized_user=user,
    )

    AutomationNodeService().update_node(
        user,
        node.id,
        service={"integration_id": workspace_integration.id},
    )

    node.service.refresh_from_db()
    assert node.service.integration_id == workspace_integration.id


@pytest.mark.django_db
def test_update_node_rejects_a_workspace_integration_of_another_workspace(
    data_fixture,
):
    user = data_fixture.create_user()
    node = data_fixture.create_local_baserow_create_row_action_node(user=user)
    other_integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(user=user),
        authorized_user=user,
    )

    with pytest.raises(RequestBodyValidationException) as exc:
        AutomationNodeService().update_node(
            user,
            node.id,
            service={"integration_id": other_integration.id},
        )

    # Answered like an integration that doesn't exist.
    assert exc.value.detail["detail"]["integration_id"][0]["detail"] == (
        f"The integration with ID {other_integration.id} does not exist."
    )


@pytest.mark.django_db
def test_create_node_updates_workflow_dirty_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    When a node is created, the workflow's dirty cache flag should be set
    so that the test clone knows to create a new clone instead of
    reusing the last one.
    """

    user = data_fixture.create_user()
    node = data_fixture.create_automation_node(user=user)
    workflow = node.workflow

    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)

    assert global_cache.get(cache_key, default=False) is False

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeService().create_node(
            user,
            node_type=automation_node_type_registry.get("local_baserow_create_row"),
            workflow=workflow,
            reference_node_id=node.id,
            position="south",
            output="",
        )

    assert global_cache.get(cache_key, default=True) is True


@pytest.mark.django_db
def test_duplicate_node_updates_workflow_dirty_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    When a node is duplicated, the workflow's dirty cache flag should be set
    so that the test clone knows to create a new clone instead of
    reusing the last one.
    """

    user = data_fixture.create_user()
    node = data_fixture.create_local_baserow_create_row_action_node(user=user)

    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(node.workflow.id)

    assert global_cache.get(cache_key, default=False) is False

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeService().duplicate_node(user, node.id)

    assert global_cache.get(cache_key, default=True) is True


@pytest.mark.django_db
def test_delete_node_updates_workflow_dirty_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    When a node is deleted, the workflow's dirty cache flag should be set
    so that the test clone knows to create a new clone instead of
    reusing the last one.
    """

    user = data_fixture.create_user()
    node = data_fixture.create_automation_node(user=user)

    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(node.workflow.id)

    assert global_cache.get(cache_key, default=False) is False

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeService().delete_node(user, node.id)

    assert global_cache.get(cache_key, default=True) is True


@pytest.mark.django_db
def test_replace_node_clears_the_note(data_fixture: Fixtures):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    original_node = data_fixture.create_automation_node(
        workflow=workflow, label="Invoice", note="Creates the invoice row"
    )

    replace_result = AutomationNodeService().replace_node(
        user, original_node.id, "local_baserow_update_row"
    )

    assert replace_result.node.id != original_node.id
    assert replace_result.node.note == ""


@pytest.mark.django_db
def test_create_node_refuses_a_next_output_the_new_node_does_not_have(
    data_fixture: Fixtures,
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    after = data_fixture.create_automation_node(workflow=workflow, type="smtp_email")
    graph_before = dict(workflow.get_graph().graph)
    node_count = AutomationNode.objects.count()
    node_type = automation_node_type_registry.get("local_baserow_create_row")

    # The node row is written before the check, so callers run it in a transaction.
    with pytest.raises(AutomationNodeMissingOutput), transaction.atomic():
        AutomationNodeService().create_node(
            user,
            node_type,
            workflow,
            reference_node_id=trigger.id,
            next_output="not-an-output",
        )

    assert AutomationNode.objects.count() == node_count
    workflow.reload_graph()
    assert workflow.graph[str(trigger.id)]["next"] == {"": [after.id]}
    assert workflow.graph == graph_before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("rollback", [False, True])
def test_update_node_publishes_invalidation_only_after_commit(data_fixture, rollback):
    """The dirty flag follows the committed edit, including rollback behavior."""

    user = data_fixture.create_user()
    node = data_fixture.create_automation_node(user=user)
    original_label = node.label
    key = WORKFLOW_DIRTY_CACHE_KEY.format(node.workflow_id)
    assert global_cache.get(key, default=False) is False

    with transaction.atomic():
        AutomationNodeService().update_node(user, node.id, label="Changed label")
        assert global_cache.get(key, default=True) is False
        if rollback:
            transaction.set_rollback(True)

    node.refresh_from_db()
    assert node.label == (original_label if rollback else "Changed label")
    assert global_cache.get(key, default=True) is (not rollback)
