from unittest.mock import MagicMock

import pytest

from baserow.contrib.automation.workflows.actions import (
    CreateAutomationWorkflowActionType,
    DeleteAutomationWorkflowActionType,
    DuplicateAutomationWorkflowActionType,
    OrderAutomationWorkflowActionType,
    UpdateAutomationWorkflowActionType,
)
from baserow.contrib.automation.workflows.constants import WorkflowState
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.core.action.handler import ActionHandler
from baserow.core.action.models import Action
from baserow.test_utils.helpers import assert_undo_redo_actions_are_valid


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_create_do(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    assert automation.workflows.count() == 0

    workflow = CreateAutomationWorkflowActionType.do(
        user, automation.id, {"name": "test"}
    )
    assert automation.workflows.first() == workflow


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_create_undo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)

    # Create a workflow
    workflow = CreateAutomationWorkflowActionType.do(
        user, automation.id, {"name": "test"}
    )
    assert automation.workflows.count() == 1

    params = CreateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
    )

    # Now undo the creation
    CreateAutomationWorkflowActionType.undo(user, params, MagicMock())

    assert automation.workflows.count() == 0


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_create_redo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)

    # Create a workflow
    workflow = CreateAutomationWorkflowActionType.do(
        user, automation.id, {"name": "test"}
    )
    assert automation.workflows.count() == 1

    # Undo the creation, i.e. delete it
    params = CreateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
    )
    CreateAutomationWorkflowActionType.undo(user, params, MagicMock())
    assert automation.workflows.count() == 0

    # Now redo the deletion, i.e. the workflow should be restored
    CreateAutomationWorkflowActionType.redo(user, params, MagicMock())
    assert automation.workflows.count() == 1


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_update_do(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name="test"
    )

    workflow = UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"name": "test1"}
    )

    workflow.refresh_from_db()
    assert workflow.name == "test1"


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_update_undo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name="test"
    )

    workflow = UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"name": "test1"}
    )

    workflow.refresh_from_db()
    assert workflow.name == "test1"

    params = UpdateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
        workflow_original_params={"name": "test1"},
        workflow_new_params={"name": "test2"},
    )
    UpdateAutomationWorkflowActionType.undo(user, params, MagicMock())

    workflow.refresh_from_db()
    assert workflow.name == "test1"


SESSION_ID = "session"


def _published_workflow(data_fixture):
    user = data_fixture.create_user(session_id=SESSION_ID)
    workflow = data_fixture.create_automation_workflow(user=user, name="before")
    published = AutomationWorkflowHandler().publish(workflow)
    scopes = [UpdateAutomationWorkflowActionType.scope(workflow.automation_id)]
    return user, workflow, published, scopes


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_pause_restores_the_published_state(data_fixture):
    user, workflow, published, scopes = _published_workflow(data_fixture)

    UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"state": WorkflowState.PAUSED, "name": "after"}
    )
    published.refresh_from_db()
    assert published.state == WorkflowState.PAUSED

    undone = ActionHandler.undo(user, scopes, SESSION_ID)
    assert_undo_redo_actions_are_valid(undone, [UpdateAutomationWorkflowActionType])
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "before"
    assert published.state == WorkflowState.LIVE

    redone = ActionHandler.redo(user, scopes, SESSION_ID)
    assert_undo_redo_actions_are_valid(redone, [UpdateAutomationWorkflowActionType])
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "after"
    assert published.state == WorkflowState.PAUSED


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_keeps_a_disabled_workflow_disabled(data_fixture):
    user, workflow, published, scopes = _published_workflow(data_fixture)

    UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"state": WorkflowState.PAUSED, "name": "after"}
    )
    UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"state": WorkflowState.LIVE}
    )
    published.refresh_from_db()
    AutomationWorkflowHandler().disable_workflow(published)

    # Undoes the resume and then the pause, which would make the workflow live.
    for expected_name in ["after", "before"]:
        undone = ActionHandler.undo(user, scopes, SESSION_ID)
        assert_undo_redo_actions_are_valid(undone, [UpdateAutomationWorkflowActionType])
        workflow.refresh_from_db()
        published.refresh_from_db()
        assert workflow.name == expected_name
        assert published.state == WorkflowState.DISABLED

    for _ in range(2):
        redone = ActionHandler.redo(user, scopes, SESSION_ID)
        assert_undo_redo_actions_are_valid(redone, [UpdateAutomationWorkflowActionType])
        workflow.refresh_from_db()
        published.refresh_from_db()
        assert workflow.name == "after"
        assert published.state == WorkflowState.DISABLED


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_skips_a_stored_draft_state(data_fixture):
    user, workflow, published, scopes = _published_workflow(data_fixture)

    UpdateAutomationWorkflowActionType.do(user, workflow.id, {"name": "after"})
    # Actions saved by older versions hold the state of the draft.
    action = Action.objects.get(type=UpdateAutomationWorkflowActionType.type)
    action.params["workflow_original_params"]["state"] = "draft"
    action.params["workflow_new_params"]["state"] = "draft"
    action.save()

    ActionHandler.undo(user, scopes, SESSION_ID)
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "before"
    assert published.state == WorkflowState.LIVE

    ActionHandler.redo(user, scopes, SESSION_ID)
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "after"
    assert published.state == WorkflowState.LIVE


@pytest.mark.django_db
@pytest.mark.undo_redo
@pytest.mark.parametrize("state", [WorkflowState.LIVE, WorkflowState.PAUSED])
def test_undo_redo_rename_keeps_the_published_state(data_fixture, state):
    user, workflow, published, scopes = _published_workflow(data_fixture)

    UpdateAutomationWorkflowActionType.do(user, workflow.id, {"name": "after"})
    # Changed after the rename, so undo must not bring back an older state.
    published.state = state
    published.save(update_fields=["state"])

    ActionHandler.undo(user, scopes, SESSION_ID)
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "before"
    assert published.state == state

    ActionHandler.redo(user, scopes, SESSION_ID)
    workflow.refresh_from_db()
    published.refresh_from_db()
    assert workflow.name == "after"
    assert published.state == state


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_update_redo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name="test"
    )

    workflow = UpdateAutomationWorkflowActionType.do(
        user, workflow.id, {"name": "test1"}
    )

    params = UpdateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
        workflow_original_params={"name": "test1"},
        workflow_new_params={"name": "test2"},
    )
    UpdateAutomationWorkflowActionType.undo(user, params, MagicMock())

    workflow.refresh_from_db()
    assert workflow.name == "test1"

    UpdateAutomationWorkflowActionType.redo(user, params, MagicMock())

    # Ensure that the undone action is reversed
    workflow.refresh_from_db()
    assert workflow.name == "test2"


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_delete_do(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name="test"
    )
    assert automation.workflows.count() == 1

    workflow = DeleteAutomationWorkflowActionType.do(user, workflow.id)

    assert automation.workflows.count() == 0


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_delete_undo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_name = "test"
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name=workflow_name
    )
    workflow_id = workflow.id

    assert automation.workflows.count() == 1
    workflow = DeleteAutomationWorkflowActionType.do(user, workflow_id)
    assert automation.workflows.count() == 0

    # Undo the deletion
    params = DeleteAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow_id,
        workflow_name=workflow_name,
    )
    workflow = DeleteAutomationWorkflowActionType.undo(user, params, MagicMock())

    # Ensure the workflow exists
    assert automation.workflows.count() == 1


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_delete_redo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_name = "test"
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name=workflow_name
    )
    workflow_id = workflow.id

    workflow = DeleteAutomationWorkflowActionType.do(user, workflow_id)

    # Undo the deletion
    params = DeleteAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow_id,
        workflow_name=workflow_name,
    )
    DeleteAutomationWorkflowActionType.undo(user, params, MagicMock())

    # Ensure the workflow exists
    assert automation.workflows.count() == 1

    # Reverse the undo; the workflow should no longer exist
    DeleteAutomationWorkflowActionType.redo(user, params, MagicMock())
    assert automation.workflows.count() == 0


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_duplicate_do(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(name="test", user=user)
    automation = workflow.automation

    assert automation.workflows.count() == 1

    duplicated_workflow = DuplicateAutomationWorkflowActionType.do(user, workflow)

    assert automation.workflows.count() == 2
    assert automation.workflows.first() == workflow
    assert automation.workflows.last() == duplicated_workflow


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_duplicate_undo(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(name="test", user=user)
    automation = workflow.automation

    # Duplicate the workflow
    duplicated_workflow = DuplicateAutomationWorkflowActionType.do(user, workflow)
    assert automation.workflows.count() == 2

    params = DuplicateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=duplicated_workflow.id,
        workflow_name=duplicated_workflow.name,
        original_workflow_id=workflow.id,
        original_workflow_name=workflow.name,
    )

    # Now undo the duplication
    DuplicateAutomationWorkflowActionType.undo(user, params, MagicMock())

    assert automation.workflows.count() == 1
    assert automation.workflows.first() == workflow


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_duplicate_redo(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(name="test", user=user)
    automation = workflow.automation

    # Duplicate the workflow
    duplicated_workflow = DuplicateAutomationWorkflowActionType.do(user, workflow)
    assert automation.workflows.count() == 2

    # Now undo the duplication
    params = DuplicateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=duplicated_workflow.id,
        workflow_name=duplicated_workflow.name,
        original_workflow_id=workflow.id,
        original_workflow_name=workflow.name,
    )
    DuplicateAutomationWorkflowActionType.undo(user, params, MagicMock())
    assert automation.workflows.count() == 1

    # Now redo the last action, i.e. the duplicated workflow should be restored
    DuplicateAutomationWorkflowActionType.redo(user, params, MagicMock())
    assert automation.workflows.count() == 2
    assert automation.workflows.first() == workflow
    assert automation.workflows.last() == duplicated_workflow


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_order_do(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1"
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2"
    )

    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_1.id, workflow_2.id]

    # Reverse the order
    OrderAutomationWorkflowActionType.do(
        user, automation.id, [workflow_2.id, workflow_1.id]
    )
    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_2.id, workflow_1.id]


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_order_undo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1"
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2"
    )

    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_1.id, workflow_2.id]

    # Reverse the order
    OrderAutomationWorkflowActionType.do(
        user, automation.id, [workflow_2.id, workflow_1.id]
    )

    # Now undo the ordering
    params = OrderAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflows_order=[workflow_2.id, workflow_1.id],
        original_workflows_order=[workflow_1.id, workflow_2.id],
    )
    OrderAutomationWorkflowActionType.undo(user, params, MagicMock())

    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_1.id, workflow_2.id]


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_order_redo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1"
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2"
    )

    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_1.id, workflow_2.id]

    # Reverse the order
    OrderAutomationWorkflowActionType.do(
        user, automation.id, [workflow_2.id, workflow_1.id]
    )

    # Now undo the ordering
    params = OrderAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflows_order=[workflow_2.id, workflow_1.id],
        original_workflows_order=[workflow_1.id, workflow_2.id],
    )
    OrderAutomationWorkflowActionType.undo(user, params, MagicMock())

    # Finally reverse the undo; the state should be the initial reversal action
    OrderAutomationWorkflowActionType.redo(user, params, MagicMock())
    workflows_order = AutomationWorkflowHandler().get_workflows_order(automation)
    assert workflows_order == [workflow_2.id, workflow_1.id]


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_update_description_undo_redo(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, description="Before"
    )

    UpdateAutomationWorkflowActionType.do(user, workflow.id, {"description": "After"})

    workflow.refresh_from_db()
    assert workflow.description == "After"

    params = UpdateAutomationWorkflowActionType.Params(
        automation_id=automation.id,
        automation_name=automation.name,
        workflow_id=workflow.id,
        workflow_name=workflow.name,
        workflow_original_params={"description": "Before"},
        workflow_new_params={"description": "After"},
    )
    UpdateAutomationWorkflowActionType.undo(user, params, MagicMock())

    workflow.refresh_from_db()
    assert workflow.description == "Before"

    UpdateAutomationWorkflowActionType.redo(user, params, MagicMock())

    workflow.refresh_from_db()
    assert workflow.description == "After"
