import datetime
import re
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import QuerySet
from django.db.utils import IntegrityError
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from freezegun import freeze_time

from baserow.contrib.automation.constants import WORKFLOW_DESCRIPTION_MAX_LEN
from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationNodeResult,
    AutomationWorkflowHistory,
)
from baserow.contrib.automation.models import Automation, AutomationWorkflow
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.node_types import (
    CoreManualTriggerNodeType,
    CorePeriodicTriggerNodeType,
    LocalBaserowRowsCreatedTriggerNodeType,
)
from baserow.contrib.automation.workflows.actions import (
    UpdateAutomationWorkflowActionType,
)
from baserow.contrib.automation.workflows.constants import (
    ALLOW_TEST_RUN_MINUTES,
    WORKFLOW_DIRTY_CACHE_KEY,
    WorkflowState,
)
from baserow.contrib.automation.workflows.exceptions import (
    AutomationWorkflowBeforeRunError,
    AutomationWorkflowDoesNotExist,
    AutomationWorkflowNotInAutomation,
    AutomationWorkflowRateLimited,
    AutomationWorkflowTooManyErrors,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.integrations.core.constants import PERIODIC_INTERVAL_DAY
from baserow.contrib.integrations.core.inbound_email import InboundEmail
from baserow.contrib.integrations.core.models import (
    HTTPFormData,
    HTTPHeader,
    HTTPQueryParam,
)
from baserow.core.action.handler import ActionHandler
from baserow.core.cache import global_cache, local_cache
from baserow.core.notifications.models import Notification, NotificationRecipient
from baserow.core.registries import ImportExportConfig
from baserow.core.services.models import Service
from baserow.core.services.registries import service_type_registry
from baserow.core.subjects import UserSubjectType
from baserow.core.trash.handler import TrashHandler
from tests.baserow.contrib.automation.history.utils import assert_history

WORKFLOWS_MODULE = "baserow.contrib.automation.workflows"
HANDLER_MODULE = f"{WORKFLOWS_MODULE}.handler"
HANDLER_PATH = f"{HANDLER_MODULE}.AutomationWorkflowHandler"
TRASH_TYPES_PATH = f"{WORKFLOWS_MODULE}.trash_types"


@pytest.mark.django_db
def test_get_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    assert AutomationWorkflowHandler().get_workflow(workflow.id).id == workflow.id


@pytest.mark.django_db
def test_get_workflow_excludes_trashed_application(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    automation = workflow.automation

    # Trash the automation application
    TrashHandler.trash(user, automation.workspace, automation, automation)

    with pytest.raises(AutomationWorkflowDoesNotExist):
        AutomationWorkflowHandler().get_workflow(workflow.id)


@pytest.mark.django_db
def test_get_workflows(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    workflows = AutomationWorkflowHandler().get_workflows(workflow.automation.id)
    assert [w.id for w in workflows] == [workflow.id]


@pytest.mark.django_db
def test_get_workflows_excludes_trashed_application(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    automation = workflow.automation

    # Trash the automation application
    TrashHandler.trash(user, automation.workspace, automation, automation)

    workflows = AutomationWorkflowHandler().get_workflows(workflow.id)
    assert workflows.count() == 0


@pytest.mark.django_db
def test_get_workflow_does_not_exist():
    with pytest.raises(AutomationWorkflowDoesNotExist):
        AutomationWorkflowHandler().get_workflow(123)


@pytest.mark.django_db
def test_get_workflow_base_queryset(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    # With selecting related
    base_queryset = AutomationWorkflow.objects.exclude(id=workflow.id)

    with pytest.raises(AutomationWorkflowDoesNotExist):
        AutomationWorkflowHandler().get_workflow(
            workflow.id, base_queryset=base_queryset
        )


@pytest.mark.django_db
def test_create_workflow(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    expected_order = AutomationWorkflow.get_last_order(automation)

    workflow = AutomationWorkflowHandler().create_workflow(automation, "test")

    assert workflow.order == expected_order
    assert workflow.name == "test"


@pytest.mark.django_db
def test_create_workflow_integrity_error(data_fixture):
    unexpected_error = IntegrityError("unexpected integrity error")
    workflow = data_fixture.create_automation_workflow(name="test")

    with patch(
        f"{HANDLER_MODULE}.AutomationWorkflow.objects.create",
        side_effect=unexpected_error,
    ):
        with pytest.raises(IntegrityError) as exc_info:
            AutomationWorkflowHandler().create_workflow(
                workflow.automation, name="test"
            )

        assert str(exc_info.value) == "unexpected integrity error"


@pytest.mark.django_db
def test_export_workflow_excludes_notification_recipients_when_not_duplicating(
    data_fixture,
):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    recipient = data_fixture.create_user(workspace=automation.workspace)
    workflow = data_fixture.create_automation_workflow(automation=automation)
    workflow.notification_recipients.add(recipient)

    exported_workflow = AutomationWorkflowHandler().export_workflow(
        workflow,
        import_export_config=ImportExportConfig(
            include_permission_data=True,
            is_duplicate=False,
        ),
    )

    assert exported_workflow["notification_recipient_emails"] == []


@pytest.mark.django_db
def test_export_workflow_with_manual_trigger(data_fixture):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=CoreManualTriggerNodeType.type
    )

    exported_workflow = AutomationWorkflowHandler().export_workflow(workflow)

    assert exported_workflow["nodes"][0]["type"] == CoreManualTriggerNodeType.type
    assert exported_workflow["nodes"][0]["service"]["type"] == "manual"


@pytest.mark.django_db
def test_export_workflow_passes_sensitive_data_config_to_node_service(data_fixture):
    workflow = data_fixture.create_automation_workflow(create_trigger=False)
    node = data_fixture.create_automation_node(
        workflow=workflow,
        type="http_request",
        service_kwargs={
            "url": "https://example.com/endpoint",
            "body_content": "secret",
        },
    )
    HTTPHeader.objects.create(
        service=node.service,
        key="Authorization",
        value="Bearer secret",
    )
    HTTPQueryParam.objects.create(
        service=node.service,
        key="api_key",
        value="secret",
    )
    HTTPFormData.objects.create(
        service=node.service,
        key="token",
        value="secret",
    )

    sanitized_export = AutomationWorkflowHandler().export_workflow(
        workflow,
        import_export_config=ImportExportConfig(
            include_permission_data=False,
            exclude_sensitive_data=True,
        ),
    )
    normal_export = AutomationWorkflowHandler().export_workflow(
        workflow,
        import_export_config=ImportExportConfig(
            include_permission_data=False,
            exclude_sensitive_data=False,
        ),
    )

    sanitized_service = sanitized_export["nodes"][0]["service"]
    normal_service = normal_export["nodes"][0]["service"]

    assert sanitized_service["url"] == normal_service["url"]
    assert sanitized_service["headers"] == [{"key": "Authorization", "value": None}]
    assert sanitized_service["query_params"] == [{"key": "api_key", "value": None}]
    assert sanitized_service["form_data"] == [{"key": "token", "value": None}]
    assert sanitized_service["body_content"] is None
    assert normal_service["headers"]
    assert normal_service["query_params"]
    assert normal_service["form_data"]
    assert normal_service["body_content"] == node.service.body_content


@pytest.mark.django_db
def test_exported_workflow_import_maps_notification_recipients_to_target_workspace(
    data_fixture,
):
    source_workspace = data_fixture.create_workspace()
    target_workspace = data_fixture.create_workspace()

    shared_recipient = data_fixture.create_user(
        email="shared-recipient@example.com", workspace=source_workspace
    )
    source_only_recipient = data_fixture.create_user(
        email="source-only-recipient@example.com", workspace=source_workspace
    )
    target_only_user = data_fixture.create_user(
        email="target-only-user@example.com", workspace=target_workspace
    )
    data_fixture.create_user_workspace(
        workspace=target_workspace, user=shared_recipient
    )

    source_automation = data_fixture.create_automation_application(
        workspace=source_workspace
    )
    source_workflow = data_fixture.create_automation_workflow(
        automation=source_automation,
        create_trigger=False,
    )
    source_workflow.notification_recipients.add(shared_recipient, source_only_recipient)

    exported_workflow = AutomationWorkflowHandler().export_workflow(
        source_workflow,
        import_export_config=ImportExportConfig(
            include_permission_data=True,
            is_duplicate=True,
        ),
    )

    assert exported_workflow["notification_recipient_emails"] == [
        shared_recipient.email,
        source_only_recipient.email,
    ]

    target_automation = data_fixture.create_automation_application(
        workspace=target_workspace
    )

    imported_workflow = AutomationWorkflowHandler().import_workflow(
        target_automation,
        exported_workflow,
        {},
    )

    assert list(imported_workflow.notification_recipients.all()) == [shared_recipient]
    assert target_only_user not in imported_workflow.notification_recipients.all()


@patch(f"{TRASH_TYPES_PATH}.automation_workflow_deleted")
@pytest.mark.django_db
def test_delete_workflow(workflow_deleted_mock, data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow()

    previous_count = AutomationWorkflow.objects.count()

    AutomationWorkflowHandler().delete_workflow(user, workflow)

    assert AutomationWorkflow.objects.count() == previous_count - 1
    workflow_deleted_mock.send.assert_called_once()


@pytest.mark.django_db
def test_update_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    AutomationWorkflowHandler().update_workflow(workflow, name="new")

    workflow.refresh_from_db()

    assert workflow.name == "new"


@pytest.mark.django_db
def test_update_workflow_name_not_unique(data_fixture):
    workflow_1 = data_fixture.create_automation_workflow(name="test1")
    workflow_2 = data_fixture.create_automation_workflow(
        automation=workflow_1.automation, name="test2"
    )

    AutomationWorkflowHandler().update_workflow(workflow_2, name=workflow_1.name)

    workflow_1.refresh_from_db()
    assert workflow_1.name == "test1"
    workflow_2.refresh_from_db()
    assert workflow_2.name == "test1"


@pytest.mark.django_db
def test_update_workflow_integrity_error(data_fixture):
    workflow_1 = data_fixture.create_automation_workflow(name="test1")
    workflow_2 = data_fixture.create_automation_workflow(
        automation=workflow_1.automation, name="test2"
    )
    unexpected_error = IntegrityError("unexpected integrity error")
    workflow_2.save = MagicMock(side_effect=unexpected_error)

    with pytest.raises(IntegrityError) as exc_info:
        AutomationWorkflowHandler().update_workflow(workflow_2, name="foo")

    assert str(exc_info.value) == "unexpected integrity error"


@pytest.mark.django_db
def test_order_workflows(data_fixture):
    automation = data_fixture.create_automation_application()
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1", order=10
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2", order=20
    )

    assert AutomationWorkflowHandler().order_workflows(
        automation, [workflow_2.id, workflow_1.id]
    ) == [
        workflow_2.id,
        workflow_1.id,
    ]

    workflow_1.refresh_from_db()
    workflow_2.refresh_from_db()

    assert workflow_1.order > workflow_2.order


@pytest.mark.django_db
def test_order_workflows_excludes_trashed_application(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1", order=10
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2", order=20
    )

    # Trash the automation application
    TrashHandler.trash(user, automation.workspace, automation, automation)

    with pytest.raises(AutomationWorkflowNotInAutomation) as e:
        AutomationWorkflowHandler().order_workflows(
            automation, [workflow_2.id, workflow_1.id]
        )

    assert (
        str(e.value)
        == f"The workflow {workflow_2.id} does not belong to the automation."
    )


@pytest.mark.django_db
def test_order_workflows_not_in_automation(data_fixture):
    automation = data_fixture.create_automation_application()
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation, name="test1", order=10
    )
    workflow_2 = data_fixture.create_automation_workflow(
        automation=automation, name="test2", order=20
    )

    base_qs = AutomationWorkflow.objects.filter(id=workflow_2.id)

    with pytest.raises(AutomationWorkflowNotInAutomation):
        AutomationWorkflowHandler().order_workflows(
            automation, [workflow_2.id, workflow_1.id], base_qs=base_qs
        )


@pytest.mark.django_db
def test_duplicate_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow(name="test")

    previous_count = AutomationWorkflow.objects.count()

    workflow_clone = AutomationWorkflowHandler().duplicate_workflow(workflow)

    assert AutomationWorkflow.objects.count() == previous_count + 1
    assert workflow_clone.id != workflow.id
    assert workflow_clone.name != workflow.name
    assert workflow_clone.order != workflow.order


@pytest.mark.django_db
def test_duplicate_workflow_with_nodes(data_fixture):
    workflow = data_fixture.create_automation_workflow(name="test")
    data_fixture.create_core_router_action_node_with_edges(
        workflow=workflow,
        reference_node=workflow.get_trigger(),
    )

    reference = {
        "0": "local_baserow_rows_created",
        "fallback node": {},
        "output edge 1": {},
        "output edge 2": {},
        "router": {
            "next": {
                "Default": ["fallback node"],
                "Do that": ["output edge 2"],
                "Do this": ["output edge 1"],
            }
        },
        "local_baserow_rows_created": {"next": {"": ["router"]}},
    }

    workflow.assert_reference(reference)

    workflow_clone = AutomationWorkflowHandler().duplicate_workflow(workflow)

    workflow_clone.assert_reference(reference)


@pytest.mark.django_db
def test_import_workflow_only(data_fixture):
    automation = data_fixture.create_automation_application()

    serialized_workflow = {
        "name": "new workflow",
        "id": 1,
        "order": 88,
        "state": "draft",
    }

    id_mapping = {}

    workflow = AutomationWorkflowHandler().import_workflow_only(
        automation,
        serialized_workflow,
        id_mapping,
    )

    assert id_mapping["automation_workflows"] == {
        serialized_workflow["id"]: workflow.id
    }


@pytest.mark.django_db
def test_export_prepared_values(data_fixture):
    workflow = data_fixture.create_automation_workflow(name="test")

    result = AutomationWorkflowHandler().export_prepared_values(workflow)

    assert result == {
        "name": "test",
        "description": "",
        "allow_test_run_until": None,
        "notification_recipients": [],
        "untrusted_content": False,
    }


@pytest.mark.django_db
def test_publish_returns_published_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    published_workflow = AutomationWorkflowHandler().publish(workflow)

    workflow.refresh_from_db()

    assert workflow.is_published is True
    # Existing workflow shouldn't be affected
    assert workflow.state == WorkflowState.DRAFT

    assert published_workflow.automation.workspace is None
    assert published_workflow.automation.published_from == workflow

    assert published_workflow.is_published is True
    assert published_workflow.state == WorkflowState.LIVE


@pytest.mark.django_db
@pytest.mark.parametrize("state", [WorkflowState.LIVE, WorkflowState.TEST_CLONE])
@pytest.mark.parametrize("owner", ["automation", "workspace"])
def test_execution_copy_preserves_local_baserow_authorized_subject(
    data_fixture, state, owner
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    automation = data_fixture.create_automation_application(workspace=workspace)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, create_trigger=False
    )
    identity = data_fixture.create_identity(
        workspace=workspace, name="Automation identity"
    )
    integration_owner = (
        automation
        if owner == "automation"
        else data_fixture.create_shared_application(workspace=workspace)
    )
    integration = data_fixture.create_local_baserow_integration(
        application=integration_owner,
        authorized_user=user,
        authorized_identity=identity,
    )
    trigger = data_fixture.create_core_http_trigger_node(workflow=workflow)
    data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow,
        reference_node=trigger,
        service_kwargs={"integration": integration},
    )

    cloned_automation, _ = AutomationWorkflowHandler()._clone_workflow(workflow, state)

    cloned_integration = cloned_automation.integrations.get().specific
    assert cloned_integration.authorized_subject == identity


@pytest.mark.django_db
def test_publish_disables_older_copies_and_leaves_them_to_the_cleanup(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    published_1 = handler.publish(workflow)
    published_2 = handler.publish(workflow)
    published_3 = handler.publish(workflow)

    published_1.refresh_from_db()
    published_2.refresh_from_db()
    assert published_1.state == WorkflowState.DISABLED
    assert published_2.state == WorkflowState.DISABLED
    assert published_3.state == WorkflowState.LIVE
    assert handler.get_published_workflow(workflow, with_cache=False) == published_3


@pytest.mark.django_db
def test_clear_old_history_deletes_the_copies_a_publish_replaced(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    test_clone_automation, _ = handler._clone_workflow(
        workflow, WorkflowState.TEST_CLONE
    )
    test_clone_workflow = test_clone_automation.workflows.first()
    data_fixture.create_automation_workflow_history(
        original_workflow=workflow,
        workflow=test_clone_workflow,
        status=HistoryStatusChoices.SUCCESS,
    )
    published_1 = handler.publish(workflow)
    published_2 = handler.publish(workflow)
    published_3 = handler.publish(workflow)

    handler.clear_old_history()

    assert not AutomationWorkflow.objects_and_trash.filter(
        id__in=[published_1.id, published_2.id]
    ).exists()
    assert handler.get_published_workflow(workflow, with_cache=False) == published_3
    # A test clone with history is kept.
    test_clone_workflow.refresh_from_db()
    assert test_clone_workflow.state == WorkflowState.TEST_CLONE


@pytest.mark.django_db
def test_clear_old_history_leaves_no_service_of_a_deleted_copy(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    data_fixture.create_local_baserow_rows_created_trigger_node(workflow=workflow)
    data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)
    handler = AutomationWorkflowHandler()
    published_1 = handler.publish(workflow)
    published_2 = handler.publish(workflow)

    def service_ids(published):
        return list(
            AutomationNode.objects.filter(workflow=published).values_list(
                "service_id", flat=True
            )
        )

    old_service_ids = service_ids(published_1)
    kept_service_ids = service_ids(published_2)
    assert len(old_service_ids) == len(kept_service_ids) >= 2

    handler.clear_old_history()

    assert not Service.objects_and_trash.filter(id__in=old_service_ids).exists()
    assert Service.objects.filter(id__in=kept_service_ids).count() == len(
        kept_service_ids
    )


@pytest.mark.django_db
def test_publish_disables_live_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    # Publish the workflow
    published = handler.publish(workflow)
    data_fixture.create_automation_workflow_history(
        original_workflow=workflow,
        workflow=published,
        status=HistoryStatusChoices.SUCCESS,
    )
    assert published.state == WorkflowState.LIVE

    # Edit the draft to force _ensure_published_for_run to create a new clone
    workflow.refresh_from_db()
    workflow.save()

    # Create a test clone to simulate a test run
    test_clone_automation, _ = handler._clone_workflow(
        workflow, WorkflowState.TEST_CLONE
    )
    test_clone_workflow = test_clone_automation.workflows.first()

    # The test clone should be the newest automation
    assert test_clone_automation.id > published.automation.id

    # The previously published workflow should now be disabled
    new_published = handler.publish(workflow)
    published.refresh_from_db()
    assert published.state == WorkflowState.DISABLED

    # Make sure the newly published workflow is live
    assert new_published.state == WorkflowState.LIVE

    # The test clone should be unaffected
    test_clone_workflow.refresh_from_db()
    assert test_clone_workflow.state == WorkflowState.TEST_CLONE


@pytest.mark.django_db
def test_publish_only_exports_specific_workflow(data_fixture):
    """
    In the event that an Automation app has multiple workflows, when
    a specific workflow is published, the other workflows should not
    be included in the exported Automation.
    """

    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation,
        name="foo",
    )
    data_fixture.create_automation_workflow(automation=automation, name="bar")
    data_fixture.create_automation_workflow(automation=automation, name="baz")

    published_workflow = AutomationWorkflowHandler().publish(workflow_1)

    # The 2nd and 3rd workflows should not exist in the published automation
    assert published_workflow.automation.workflows.all().count() == 1
    assert published_workflow.automation.workflows.get().name == "foo"
    assert published_workflow.automation.published_from == workflow_1


@pytest.mark.django_db
def test_get_published_workflow_returns_none(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation,
        name="foo",
    )
    data_fixture.create_automation_workflow(
        automation=automation,
        name="bar",
    )

    result = AutomationWorkflowHandler().get_published_workflow(workflow_1)

    # Since the workflow hasn't been published, there is nothing to returns
    assert result is None


@pytest.mark.django_db
def test_get_published_workflow_returns_workflow(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow_1 = data_fixture.create_automation_workflow(
        automation=automation,
        name="foo",
    )
    data_fixture.create_automation_workflow(
        automation=automation,
        name="bar",
    )

    published_workflow = AutomationWorkflowHandler().publish(workflow_1)

    result = AutomationWorkflowHandler().get_published_workflow(workflow_1)

    # Should return the published workflow
    assert result == published_workflow


@pytest.mark.django_db
def test_get_published_workflow_ignores_newer_test_clone(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    published_workflow = handler.publish(workflow)
    test_clone_automation, _ = handler._clone_workflow(
        workflow, WorkflowState.TEST_CLONE
    )
    test_clone_workflow = test_clone_automation.workflows.first()

    # Sanity check that the newer clone would win without the TEST_CLONE exclusion.
    assert test_clone_automation.id > published_workflow.automation.id
    assert test_clone_workflow.state == WorkflowState.TEST_CLONE

    result = handler.get_published_workflow(workflow, with_cache=False)

    assert result == published_workflow
    assert result != test_clone_workflow


@pytest.mark.django_db
def test_annotate_published_workflow_data_matches_get_published_workflow(data_fixture):
    handler = AutomationWorkflowHandler()

    workflow_unpublished = data_fixture.create_automation_workflow()

    workflow_published = data_fixture.create_automation_workflow()
    handler.publish(workflow_published)

    # Published twice: the latest publish must win.
    workflow_republished = data_fixture.create_automation_workflow()
    handler.publish(workflow_republished)
    handler.publish(workflow_republished)

    # A newer test clone must be ignored.
    workflow_with_clone = data_fixture.create_automation_workflow()
    handler.publish(workflow_with_clone)
    handler._clone_workflow(workflow_with_clone, WorkflowState.TEST_CLONE)

    workflows = [
        workflow_unpublished,
        workflow_published,
        workflow_republished,
        workflow_with_clone,
    ]

    annotated_by_id = {
        workflow.id: workflow
        for workflow in handler.annotate_published_workflow_data(
            AutomationWorkflow.objects.filter(id__in=[w.id for w in workflows])
        )
    }

    for workflow in workflows:
        published = handler.get_published_workflow(workflow, with_cache=False)
        annotated = annotated_by_id[workflow.id]
        if published is None:
            assert annotated.published_workflow_created_on is None
            assert annotated.published_workflow_state is None
        else:
            assert annotated.published_workflow_created_on == published.created_on
            assert annotated.published_workflow_state == published.state


@pytest.mark.django_db
def test_update_workflow_state_is_not_stored_when_never_published(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    updated = AutomationWorkflowHandler().update_workflow(
        workflow, state=WorkflowState.PAUSED
    )

    assert "state" not in updated.original_values
    assert "state" not in updated.new_values


@pytest.mark.django_db
def test_update_workflow_correctly_pauses_published_workflow(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, name="foo"
    )

    handler = AutomationWorkflowHandler()
    published_workflow = handler.publish(workflow)

    assert published_workflow.state == WorkflowState.LIVE

    # Let's pause the workflow. Note that we're passing in the original
    # workflow, not the published one. This is because the published
    # workflow is a backend-specific implementation detail.
    updated = handler.update_workflow(workflow, state=WorkflowState.PAUSED)

    assert updated.workflow == workflow
    assert updated.original_values == {
        "name": "foo",
        "description": "",
        "allow_test_run_until": None,
        "state": WorkflowState.LIVE,
        "notification_recipients": [],
        "untrusted_content": False,
    }
    assert updated.new_values == {
        "name": "foo",
        "description": "",
        "allow_test_run_until": None,
        "state": WorkflowState.PAUSED,
        "notification_recipients": [],
        "untrusted_content": False,
    }

    published_workflow.refresh_from_db()
    assert published_workflow.state == WorkflowState.PAUSED
    # The original workflow should indeed be unaffected
    workflow.refresh_from_db()
    assert workflow.state == WorkflowState.DRAFT


@pytest.mark.django_db
def test_get_original_workflow_returns_original_workflow(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    workflow = published_workflow.get_original()

    assert workflow == original_workflow


@pytest.mark.django_db
def test_get_original_workflow_uses_local_cache(
    data_fixture, django_assert_num_queries
):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    with local_cache.context():
        cached_original_workflow = published_workflow.get_original()
        reloaded_published_workflow = AutomationWorkflow.objects.select_related(
            "automation"
        ).get(id=published_workflow.id)

        with django_assert_num_queries(0):
            assert (
                reloaded_published_workflow.get_original() is cached_original_workflow
            )


@pytest.mark.django_db
def test_trashing_workflow_deletes_published_workflow(data_fixture):
    user = data_fixture.create_user()
    original_workflow = data_fixture.create_automation_workflow(user=user)
    published_workflow = data_fixture.create_automation_workflow(
        user=user, state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().delete_workflow(user, original_workflow)

    original_workflow.refresh_from_db()
    assert original_workflow.trashed is True
    assert AutomationWorkflow.objects.filter(id=published_workflow.id).exists() is False


@pytest.mark.django_db
def test_check_is_rate_limited_returns_false_if_no_history_entry(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        result = AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)
        assert result is False


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((5, 5),),
)
@pytest.mark.django_db
def test_check_is_rate_limited_returns_none_if_below_limit(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(4):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.SUCCESS,
            )

        # The next attempt shouldn't be rate limited.
        result = AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)
        assert result is False


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((5, 5),),
)
@pytest.mark.django_db
def test_check_is_rate_limited_returns_false_if_workflow_history_too_old(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(5):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.SUCCESS,
            )

    # 6 seconds after the first/initial history entry
    with freeze_time("2025-08-01 14:00:06"):
        assert (
            AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)
            is False
        )


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((5, 5),),
)
@pytest.mark.django_db
def test_check_is_rate_limited_raises_if_above_limit(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(5):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.SUCCESS,
            )

        with pytest.raises(AutomationWorkflowRateLimited) as exc:
            AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)

        assert str(exc.value) == (
            "The workflow was rate limited due to too many recent or unfinished "
            "runs. Limit exceeded: 5 runs in 5 seconds."
        )


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 5),),
)
@pytest.mark.django_db
def test_check_is_rate_limited_returns_true_if_too_many_histories_in_window(
    data_fixture,
):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    for _ in range(2):
        data_fixture.create_automation_workflow_history(
            workflow=original_workflow, status=HistoryStatusChoices.STARTED
        )

    with freeze_time("2025-08-01 14:00:00"):
        with pytest.raises(AutomationWorkflowRateLimited) as exc:
            AutomationWorkflowHandler()._check_is_rate_limited(published_workflow)

        assert str(exc.value) == (
            "The workflow was rate limited due to too many recent or unfinished "
            "runs. Limit exceeded: 2 runs in 5 seconds."
        )


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 5), (4, 60)),
)
@pytest.mark.django_db
def test_check_is_rate_limited_returns_true_for_multiple_time_frames(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(3):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.SUCCESS,
            )

    with freeze_time("2025-08-01 14:00:10"):
        assert AutomationWorkflowHandler()._check_is_rate_limited(
            original_workflow
        ) is (False)

    with freeze_time("2025-08-01 14:00:30"):
        data_fixture.create_automation_workflow_history(
            workflow=original_workflow,
            status=HistoryStatusChoices.STARTED,
        )
        with pytest.raises(AutomationWorkflowRateLimited) as exc:
            AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)

        assert str(exc.value) == (
            "The workflow was rate limited due to too many recent or unfinished "
            "runs. Limit exceeded: 4 runs in 60 seconds."
        )


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 5), (4, 60), (10, 3600)),
)
@pytest.mark.django_db
def test_check_is_rate_limited_uses_a_single_query_for_multiple_windows(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(4):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.SUCCESS,
            )

        with CaptureQueriesContext(connection) as queries:
            with pytest.raises(AutomationWorkflowRateLimited) as exc:
                AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)

        assert str(exc.value) == (
            "The workflow was rate limited due to too many recent or unfinished "
            "runs. Limit exceeded: 2 runs in 5 seconds."
        )

    assert len(queries) == 1


def _create_unfinished_run(data_fixture, workflow, node_status, original_workflow=None):
    """
    Creates a `started` run of the workflow whose single node history has the given
    status: `waiting` for a run paused by a Wait node, `started` for a working run.
    """

    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        original_workflow=original_workflow or workflow,
        status=HistoryStatusChoices.STARTED,
    )
    data_fixture.create_automation_node_history(
        workflow_history=workflow_history,
        node=data_fixture.create_automation_node(workflow=workflow),
        status=node_status,
    )
    return workflow_history


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((10, 5), (30, 300), (100, 3600)),
)
@pytest.mark.django_db
def test_check_is_rate_limited_ignores_unfinished_runs_that_are_waiting(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(12):
            _create_unfinished_run(
                data_fixture, original_workflow, HistoryStatusChoices.WAITING
            )

    # Outside the 5 s window, the waiting runs only count by their start time, so
    # they stay below the 30 / 300 s and 100 / 3600 s limits.
    with freeze_time("2025-08-01 14:00:10"):
        assert (
            AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)
            is False
        )


@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((10, 5), (30, 300), (100, 3600)),
)
@pytest.mark.django_db
def test_check_is_rate_limited_still_counts_unfinished_runs_that_are_working(
    data_fixture,
):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2025-08-01 14:00:00"):
        for _ in range(10):
            _create_unfinished_run(
                data_fixture, original_workflow, HistoryStatusChoices.STARTED
            )
        # A waiting run next to them changes nothing for the working ones.
        _create_unfinished_run(
            data_fixture, original_workflow, HistoryStatusChoices.WAITING
        )

    with freeze_time("2025-08-01 14:00:10"):
        with pytest.raises(AutomationWorkflowRateLimited) as exc:
            AutomationWorkflowHandler()._check_is_rate_limited(original_workflow)

    assert str(exc.value) == (
        "The workflow was rate limited due to too many recent or unfinished "
        "runs. Limit exceeded: 10 runs in 5 seconds."
    )


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((10, 5), (30, 300), (100, 3600)),
)
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_events_are_accepted_while_more_than_ten_runs_are_waiting(
    mock_celery_task, data_fixture, django_capture_on_commit_callbacks
):
    with freeze_time("2026-01-26 12:59:00"):
        user = data_fixture.create_user()
        original_workflow = data_fixture.create_automation_workflow(user=user)
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE, user=user
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

    with freeze_time("2026-01-26 13:00:00"):
        for _ in range(11):
            _create_unfinished_run(
                data_fixture,
                published_workflow,
                HistoryStatusChoices.WAITING,
                original_workflow=original_workflow,
            )

    # Seven events, 6 s apart: before the fix each one was refused as rate limited,
    # and the seventh disabled the workflow for too many consecutive errors.
    handler = AutomationWorkflowHandler()
    for index in range(7):
        with freeze_time(f"2026-01-26 13:01:{index * 6:02d}"):
            with django_capture_on_commit_callbacks(execute=True):
                history = handler.async_start_workflow(published_workflow)

            assert history.status == HistoryStatusChoices.STARTED
            assert history.message == ""

    assert mock_celery_task.delay.call_count == 7
    assert (
        not AutomationHistoryHandler()
        .get_workflow_histories(original_workflow)
        .filter(status__in=[HistoryStatusChoices.ERROR, HistoryStatusChoices.DISABLED])
        .exists()
    )
    published_workflow.refresh_from_db()
    original_workflow.refresh_from_db()
    assert published_workflow.state == WorkflowState.LIVE
    assert original_workflow.state != WorkflowState.DISABLED


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 5),),
    AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS=5,
)
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_workflow_rate_limiter_is_checked_before_starting_celery_task(
    mock_celery_task, data_fixture, django_capture_on_commit_callbacks
):
    with freeze_time("2026-01-26 13:00:00"):
        user = data_fixture.create_user()

        original_workflow = data_fixture.create_automation_workflow(user=user)
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE, user=user
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

        handler = AutomationWorkflowHandler()
        rate_limited_error = (
            "The workflow was rate limited due to too many recent or unfinished "
            "runs. Limit exceeded: 2 runs in 5 seconds."
        )

        with django_capture_on_commit_callbacks(execute=True):
            # First 2 calls should queue workflow runs
            handler.async_start_workflow(published_workflow)
            handler.async_start_workflow(published_workflow)
        assert mock_celery_task.delay.call_count == 2

        # 3rd call should be rate limited
        handler.async_start_workflow(published_workflow)
        assert mock_celery_task.delay.call_count == 2
        assert_history(
            original_workflow, 3, "error", rate_limited_error, history_index=2
        )


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS=5,
)
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_creates_rate_limited_history_once_until_cache_reset(
    mock_celery_task, mock_before_run, data_fixture
):
    user = data_fixture.create_user()

    original_workflow = data_fixture.create_automation_workflow(user=user)
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE, user=user
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    mock_before_run.side_effect = AutomationWorkflowRateLimited(
        "The workflow was rate limited due to too many recent or unfinished runs. "
        "Limit exceeded: 2 runs in 5 seconds."
    )

    handler = AutomationWorkflowHandler()

    with freeze_time("2026-01-26 13:00:00"):
        handler.async_start_workflow(published_workflow)
        handler.async_start_workflow(published_workflow)
        handler.async_start_workflow(published_workflow)

    histories = AutomationWorkflowHistory.objects.filter(
        original_workflow=original_workflow
    )
    assert histories.count() == 1
    assert_history(
        original_workflow,
        1,
        "error",
        "The workflow was rate limited due to too many recent or unfinished runs. "
        "Limit exceeded: 2 runs in 5 seconds.",
    )
    mock_celery_task.delay.assert_not_called()

    with freeze_time("2026-01-26 13:00:06"):
        handler.async_start_workflow(published_workflow)

    histories = AutomationWorkflowHistory.objects.filter(
        original_workflow=original_workflow
    )
    assert histories.count() == 2


@pytest.mark.django_db
def test_disable_workflow_disables_original_workflow(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    now_str = "2025-08-01 14:00:00+00:00"
    with freeze_time(now_str):
        AutomationWorkflowHandler().disable_workflow(original_workflow)

    original_workflow.refresh_from_db()
    assert original_workflow.state == WorkflowState.DISABLED


@pytest.mark.django_db
def test_disable_workflow_disables_published_workflow(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    now_str = "2025-08-01 14:00:00+00:00"
    with freeze_time(now_str):
        AutomationWorkflowHandler().disable_workflow(published_workflow)

    published_workflow.refresh_from_db()
    original_workflow.refresh_from_db()

    # Ensure both published and original workflows are disabled
    assert published_workflow.state == WorkflowState.DISABLED
    assert original_workflow.state == WorkflowState.DISABLED


@pytest.mark.django_db
def test_disable_workflow_locks_the_draft_before_writing_the_published_one(
    data_fixture,
):
    # Publishing and pausing lock the draft and then write the published workflow.
    # Disabling in the other order would deadlock with a concurrent pause.
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    with CaptureQueriesContext(connection) as queries:
        AutomationWorkflowHandler().disable_workflow(published_workflow)

    statements = [query["sql"] for query in queries.captured_queries]

    def on_workflow(sql, workflow):
        return re.search(
            rf'"automation_automationworkflow"\."id" = {workflow.id}\b', sql
        )

    draft_lock = next(
        i
        for i, sql in enumerate(statements)
        if "FOR UPDATE" in sql and on_workflow(sql, original_workflow)
    )
    published_write = next(
        i
        for i, sql in enumerate(statements)
        if sql.startswith("UPDATE") and on_workflow(sql, published_workflow)
    )
    assert draft_lock < published_write


@pytest.mark.django_db(transaction=True)
def test_disable_workflow_notifies_selected_recipients(data_fixture):
    workspace = data_fixture.create_workspace()
    original_workflow = data_fixture.create_automation_workflow(
        automation=data_fixture.create_automation_application(workspace=workspace)
    )
    recipient_1 = data_fixture.create_user(workspace=workspace)
    recipient_2 = data_fixture.create_user(workspace=workspace)
    published_workflow = data_fixture.create_automation_workflow(
        automation=data_fixture.create_automation_application(workspace=workspace),
        state=WorkflowState.LIVE,
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()
    original_workflow.notification_recipients.add(recipient_1, recipient_2)

    AutomationWorkflowHandler().disable_workflow(published_workflow)

    notification = Notification.objects.get(type="automation_workflow_disabled")
    assert notification.workspace == workspace
    assert notification.data == {
        "workspace_id": workspace.id,
        "automation_id": original_workflow.automation_id,
        "workflow_id": original_workflow.id,
        "workflow_name": original_workflow.name,
    }
    assert set(
        NotificationRecipient.objects.filter(notification=notification).values_list(
            "recipient_id", flat=True
        )
    ) == {recipient_1.id, recipient_2.id}


@pytest.mark.django_db(transaction=True)
def test_disable_workflow_with_no_selected_recipients_does_not_notify(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().disable_workflow(published_workflow)

    assert Notification.objects.filter(type="automation_workflow_disabled").count() == 0


@override_settings(AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=5)
@pytest.mark.django_db
def test_check_too_many_errors_raises_if_above_limit(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    for _ in range(5):
        data_fixture.create_automation_workflow_history(
            workflow=original_workflow,
            status=HistoryStatusChoices.ERROR,
        )

    assert (
        AutomationWorkflowHandler()._check_too_many_errors(published_workflow) is False
    )

    # This 6th error should exceed the configured consecutive error limit.
    data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        status=HistoryStatusChoices.ERROR,
    )

    with pytest.raises(AutomationWorkflowTooManyErrors) as exc:
        AutomationWorkflowHandler()._check_too_many_errors(published_workflow)

    assert str(exc.value) == (
        "The workflow was disabled due to too many consecutive errors. "
        "Limit exceeded: 5 consecutive errors."
    )


@override_settings(AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=5)
@pytest.mark.django_db
def test_check_too_many_errors_does_not_trigger_for_unpublished_workflow(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    for _ in range(6):
        data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.ERROR,
        )

    assert AutomationWorkflowHandler()._check_too_many_errors(workflow) is False


@override_settings(AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=5)
@pytest.mark.django_db
def test_check_too_many_errors_ignores_errors_before_latest_publish(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(6):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

    with freeze_time("2026-03-10 12:00:00"):
        published_workflow = AutomationWorkflowHandler().publish(original_workflow)

    assert (
        AutomationWorkflowHandler()._check_too_many_errors(published_workflow) is False
    )


@override_settings(AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=5)
@pytest.mark.django_db
def test_check_too_many_errors_returns_none_if_below_limit(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    for _ in range(4):
        data_fixture.create_automation_workflow_history(
            workflow=original_workflow,
            status=HistoryStatusChoices.ERROR,
        )

    AutomationWorkflowHandler()._check_too_many_errors(original_workflow)

    # The next history is not an error, which should break the
    # consecutive count.
    data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        status=HistoryStatusChoices.SUCCESS,
    )

    AutomationWorkflowHandler()._check_too_many_errors(original_workflow)

    # Create another 4 errors
    for _ in range(4):
        data_fixture.create_automation_workflow_history(
            workflow=original_workflow,
            status=HistoryStatusChoices.ERROR,
        )

    # This should still be False, because it is below the threshold of 5
    AutomationWorkflowHandler()._check_too_many_errors(original_workflow)


@override_settings(
    AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=10,
    AUTOMATION_WORKFLOW_ERROR_LIMITS=((5, 30),),
)
@pytest.mark.django_db
def test_check_too_many_errors_raises_if_above_error_window_limit(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()

    with freeze_time("2026-03-10 09:59:00"):
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(5):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

        assert (
            AutomationWorkflowHandler()._check_too_many_errors(published_workflow)
            is False
        )

        data_fixture.create_automation_workflow_history(
            workflow=original_workflow,
            status=HistoryStatusChoices.ERROR,
        )

        with pytest.raises(AutomationWorkflowTooManyErrors) as exc:
            AutomationWorkflowHandler()._check_too_many_errors(published_workflow)

        assert str(exc.value) == (
            "The workflow was disabled due to too many recent errors. "
            "Limit exceeded: 5 errors in 30 seconds."
        )


@override_settings(
    AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=10,
    AUTOMATION_WORKFLOW_ERROR_LIMITS=((2, 5), (4, 60)),
)
@pytest.mark.django_db
def test_check_too_many_errors_uses_multiple_error_windows(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    with freeze_time("2026-03-10 09:59:00"):
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(3):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

    with freeze_time("2026-03-10 10:00:10"):
        assert (
            AutomationWorkflowHandler()._check_too_many_errors(published_workflow)
            is False
        )

    with freeze_time("2026-03-10 10:00:30"):
        for _ in range(2):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

        with pytest.raises(AutomationWorkflowTooManyErrors) as exc:
            AutomationWorkflowHandler()._check_too_many_errors(published_workflow)

        assert str(exc.value) == (
            "The workflow was disabled due to too many recent errors. "
            "Limit exceeded: 4 errors in 60 seconds."
        )


@override_settings(
    AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=10,
    AUTOMATION_WORKFLOW_ERROR_LIMITS=((2, 5), (4, 60), (10, 3600)),
)
@pytest.mark.django_db
def test_check_too_many_errors_uses_a_single_query_for_multiple_windows(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    with freeze_time("2026-03-10 09:59:00"):
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(5):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

        with CaptureQueriesContext(connection) as queries:
            with pytest.raises(AutomationWorkflowTooManyErrors) as exc:
                AutomationWorkflowHandler()._check_too_many_errors(published_workflow)

        assert str(exc.value) == (
            "The workflow was disabled due to too many recent errors. "
            "Limit exceeded: 2 errors in 5 seconds."
        )

    assert len(queries) == 2


@override_settings(
    AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=10,
    AUTOMATION_WORKFLOW_ERROR_LIMITS=((2, 30),),
)
@pytest.mark.django_db
def test_check_too_many_errors_ignores_errors_before_latest_publish_for_windows(
    data_fixture,
):
    original_workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(3):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.ERROR,
            )

    with freeze_time("2026-03-10 12:00:00"):
        published_workflow = handler.publish(original_workflow)
        assert handler._check_too_many_errors(published_workflow) is False


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_test_mode_on(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )

    frozen_time = "2025-06-04 11:00"
    with freeze_time(frozen_time):
        AutomationWorkflowHandler().toggle_test_run(workflow, None)

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until == datetime.datetime(
        2025, 6, 4, 11, ALLOW_TEST_RUN_MINUTES, tzinfo=datetime.timezone.utc
    )
    assert workflow.simulate_until_node is None

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_not_called()


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_test_mode_on_immediate(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=CorePeriodicTriggerNodeType.type
    )

    frozen_time = "2025-06-04 11:00"
    with freeze_time(frozen_time):
        AutomationWorkflowHandler().toggle_test_run(workflow, None)

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until == datetime.datetime(
        2025, 6, 4, 11, ALLOW_TEST_RUN_MINUTES, tzinfo=datetime.timezone.utc
    )
    assert workflow.simulate_until_node is None

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_called_once()


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_test_mode_off(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        allow_test_run_until=datetime.datetime.now(),
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
    )

    AutomationWorkflowHandler().toggle_test_run(workflow, None)

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until is None
    assert workflow.simulate_until_node is None

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_not_called()


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_simulate_mode_on(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )

    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=workflow.get_trigger()
    )

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until is None
    assert workflow.simulate_until_node.id == workflow.get_trigger().id

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_not_called()


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_simulate_mode_off(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )
    trigger = workflow.get_trigger()

    workflow.simulate_until_node = trigger
    workflow.save()

    AutomationWorkflowHandler().toggle_test_run(workflow, simulate_until_node=trigger)

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until is None
    assert workflow.simulate_until_node is None

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_not_called()


@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_updated")
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.async_start_workflow")
@pytest.mark.django_db
def test_toggle_simulate_mode_on_immediate(
    mock_async_start_workflow, mock_automation_workflow_updated, data_fixture
):
    workflow = data_fixture.create_automation_workflow(
        trigger_type=CorePeriodicTriggerNodeType.type
    )

    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=workflow.get_trigger()
    )

    workflow.refresh_from_db()

    assert workflow.allow_test_run_until is None
    assert workflow.simulate_until_node.id == workflow.get_trigger().id

    mock_automation_workflow_updated.send.assert_called_once()
    mock_async_start_workflow.assert_called_once()


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_too_many_errors(
    mock_start_workflow_celery_task, mock_before_run, data_fixture
):
    mock_before_run.side_effect = AutomationWorkflowTooManyErrors(
        "mock too many errors"
    )

    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().async_start_workflow(published_workflow)

    # The workflow shouldn't be started because before_run() should return early.
    mock_start_workflow_celery_task.delay.assert_not_called()
    assert_history(original_workflow, 1, "disabled", "mock too many errors")

    original_workflow.refresh_from_db()
    published_workflow.refresh_from_db()

    assert original_workflow.state == WorkflowState.DISABLED
    assert published_workflow.state == WorkflowState.DISABLED


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_with_simulate_until_node(
    mock_start_workflow_celery_task, data_fixture, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()
    trigger = workflow.get_trigger()
    workflow.simulate_until_node = trigger
    workflow.save(update_fields=["simulate_until_node"])

    with django_capture_on_commit_callbacks(execute=True):
        AutomationWorkflowHandler().async_start_workflow(workflow)

    workflow.refresh_from_db()
    history = workflow.workflow_histories.get()

    cloned_trigger = history.workflow.get_trigger()
    assert history.simulate_until_node_id == cloned_trigger.id
    assert workflow.simulate_until_node is None
    assert history.is_test_run is True

    mock_start_workflow_celery_task.delay.assert_called_once_with(
        history.workflow_id, history.id
    )


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_with_simulate_until_node_and_error_creates_no_history(
    mock_start_workflow_celery_task, mock_before_run, data_fixture
):
    workflow = data_fixture.create_automation_workflow()
    trigger = workflow.get_trigger()
    workflow.simulate_until_node = trigger
    workflow.save(update_fields=["simulate_until_node"])

    mock_before_run.side_effect = AutomationWorkflowBeforeRunError("unexpected error")

    AutomationWorkflowHandler().async_start_workflow(workflow)

    workflow.refresh_from_db()

    assert workflow.workflow_histories.count() == 0
    mock_start_workflow_celery_task.delay.assert_not_called()


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 4),),
    AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS=2,
    AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS=2,
)
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_rate_limited_runs_eventually_disable_workflow(
    mock_start_workflow_celery_task, data_fixture, django_capture_on_commit_callbacks
):
    original_workflow = data_fixture.create_automation_workflow()
    with freeze_time("2026-03-08 12:00:00"):
        published_workflow = data_fixture.create_automation_workflow(
            state=WorkflowState.LIVE
        )
        published_workflow.automation.published_from = original_workflow
        published_workflow.automation.save()

    with freeze_time("2026-03-10 12:00:00"):
        with django_capture_on_commit_callbacks(execute=True):
            # Two regular history entries
            AutomationWorkflowHandler().async_start_workflow(published_workflow)
            AutomationWorkflowHandler().async_start_workflow(published_workflow)
        # only this one is an error
        AutomationWorkflowHandler().async_start_workflow(published_workflow)

    assert original_workflow.workflow_histories.count() == 3

    with freeze_time("2026-03-10 12:00:03"):
        # Should create another error
        AutomationWorkflowHandler().async_start_workflow(published_workflow)
        AutomationWorkflowHandler().async_start_workflow(published_workflow)
        AutomationWorkflowHandler().async_start_workflow(published_workflow)

    assert original_workflow.workflow_histories.count() == 4

    with freeze_time("2026-03-10 12:00:06"):
        with django_capture_on_commit_callbacks(execute=True):
            AutomationWorkflowHandler().async_start_workflow(published_workflow)

        # Another error is created but we also disable the workflow
        AutomationWorkflowHandler().async_start_workflow(published_workflow)

    histories = list(
        AutomationWorkflowHistory.objects.filter(
            original_workflow=original_workflow
        ).order_by("started_on", "id")
    )

    assert len(histories) == 6

    # We should have 6 successful call
    assert mock_start_workflow_celery_task.delay.call_count == 2

    assert histories[2].status == HistoryStatusChoices.ERROR
    assert histories[2].message == (
        "The workflow was rate limited due to too many recent or unfinished runs. "
        "Limit exceeded: 2 runs in 4 seconds."
    )
    assert histories[3].status == HistoryStatusChoices.ERROR
    assert histories[3].message == (
        "The workflow was rate limited due to too many recent or unfinished runs. "
        "Limit exceeded: 2 runs in 4 seconds."
    )

    assert histories[4].status == HistoryStatusChoices.ERROR
    assert histories[4].message == (
        "The workflow was rate limited due to too many recent or unfinished runs. "
        "Limit exceeded: 2 runs in 4 seconds."
    )

    assert histories[5].status == HistoryStatusChoices.DISABLED
    assert histories[5].message == (
        "The workflow was disabled due to too many consecutive errors. "
        "Limit exceeded: 2 consecutive errors."
    )

    original_workflow.refresh_from_db()
    published_workflow.refresh_from_db()

    assert original_workflow.state == WorkflowState.DISABLED
    assert published_workflow.state == WorkflowState.DISABLED


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.transaction.on_commit")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
@patch(f"{WORKFLOWS_MODULE}.handler.automation_workflow_dispatch_started")
def test_async_start_workflow_queues_celery_task_on_commit(
    mock_automation_workflow_dispatch_started,
    mock_start_workflow_celery_task,
    mock_on_commit,
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()

    mock_on_commit.reset_mock()

    AutomationWorkflowHandler().async_start_workflow(workflow)

    history = workflow.workflow_histories.get()
    # Ensure the workflow_id is the cloned workflow, not the draft
    assert history.workflow_id != workflow.id

    mock_start_workflow_celery_task.delay.assert_not_called()

    mock_on_commit.call_args.args[0]()
    mock_start_workflow_celery_task.delay.assert_called_once_with(
        history.workflow_id, history.id
    )
    mock_automation_workflow_dispatch_started.send.assert_called_once_with(
        sender=None,
        workflow_history=history,
    )


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WORKFLOW_RATE_LIMITS=((2, 30),),
    AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS=30,
)
def test_check_is_rate_limited_ignores_runs_before_latest_publish(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with freeze_time("2026-03-10 10:00:00"):
        for _ in range(3):
            data_fixture.create_automation_workflow_history(
                workflow=original_workflow,
                status=HistoryStatusChoices.STARTED,
            )

    with freeze_time("2026-03-10 12:00:00"):
        published_workflow = handler.publish(original_workflow)
        assert handler._check_is_rate_limited(published_workflow) is False


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_before_run_error(
    mock_start_workflow_celery_task, mock_before_run, data_fixture
):
    # We already test the specific AutomationWorkflowTooManyErrors error above,
    # but we should also test that before_run() has error handling.
    mock_before_run.side_effect = AutomationWorkflowBeforeRunError("unexpected error")

    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().async_start_workflow(published_workflow)

    # The workflow shouldn't be started because before_run() should return early.
    mock_start_workflow_celery_task.delay.assert_not_called()
    assert_history(original_workflow, 1, "error", "unexpected error")

    original_workflow.refresh_from_db()
    published_workflow.refresh_from_db()

    assert original_workflow.state == WorkflowState.DRAFT
    assert published_workflow.state == WorkflowState.LIVE


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_unexpected_error_creates_history(
    mock_start_workflow_celery_task, mock_before_run, data_fixture
):
    mock_before_run.side_effect = Exception("unexpected error")

    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().async_start_workflow(published_workflow)

    mock_start_workflow_celery_task.delay.assert_not_called()
    assert_history(original_workflow, 1, "error", "Unknown exception: unexpected error")

    history = original_workflow.workflow_histories.get()
    assert history.started_on is not None
    assert history.completed_on == history.started_on

    original_workflow.refresh_from_db()
    published_workflow.refresh_from_db()

    assert original_workflow.state == WorkflowState.DRAFT
    assert published_workflow.state == WorkflowState.LIVE


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db
def test_mark_failure_for_timed_out_history(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    with freeze_time("2026-04-16 12:00:00"):
        timed_out_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
        )
        node_history = AutomationNodeHistory.objects.create(
            workflow_history=timed_out_history,
            node=workflow.get_trigger(),
            started_on=timed_out_history.started_on,
            status=HistoryStatusChoices.STARTED,
        )

    with freeze_time("2026-04-16 13:00:01"):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    error_message = "This workflow took too long and was timed out."

    timed_out_history.refresh_from_db()
    assert timed_out_history.status == HistoryStatusChoices.ERROR
    assert timed_out_history.message == error_message
    assert timed_out_history.completed_on is not None

    node_history.refresh_from_db()
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.message == error_message
    assert node_history.completed_on == timed_out_history.completed_on


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db
def test_mark_failure_for_timed_out_history_times_out_waiting_nodes(data_fixture):
    """
    A node that waits belongs to a run that is still going: when the run times
    out, the waiting node times out with it.
    """

    workflow = data_fixture.create_automation_workflow()

    with freeze_time("2026-04-16 12:00:00"):
        timed_out_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
        )
        node_history = AutomationNodeHistory.objects.create(
            workflow_history=timed_out_history,
            node=workflow.get_trigger(),
            started_on=timed_out_history.started_on,
            status=HistoryStatusChoices.WAITING,
            resume_at=timezone.now() + datetime.timedelta(hours=6),
            resume_state={"state": {"seconds": 21600}, "current_iterations": None},
        )

    with freeze_time("2026-04-16 13:00:01"):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    error_message = "This workflow took too long and was timed out."

    timed_out_history.refresh_from_db()
    assert timed_out_history.status == HistoryStatusChoices.ERROR

    node_history.refresh_from_db()
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.message == error_message
    assert node_history.completed_on == timed_out_history.completed_on


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db
def test_mark_failure_for_timed_out_history_with_cancellation_requested(
    data_fixture,
):
    """
    A timed-out run whose cancellation was requested but never noticed by the
    runner (hung node, dead worker) resolves as cancelled, not as a generic
    timeout error. Other timed-out runs still resolve as errors.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)

    with freeze_time("2026-04-16 12:00:00"):
        cancelled_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
            cancellation_requested_by=user,
            cancellation_requested_on=timezone.now(),
        )
        cancelled_node_history = AutomationNodeHistory.objects.create(
            workflow_history=cancelled_history,
            node=workflow.get_trigger(),
            started_on=cancelled_history.started_on,
            status=HistoryStatusChoices.STARTED,
        )
        timed_out_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
        )

    with freeze_time("2026-04-16 12:59:00"):
        # Cancellation requested, but the run hasn't timed out yet.
        running_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
            cancellation_requested_by=user,
            cancellation_requested_on=timezone.now(),
        )

    with freeze_time("2026-04-16 13:00:01"):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    error_message = "This workflow took too long and was timed out."

    cancelled_history.refresh_from_db()
    assert cancelled_history.status == HistoryStatusChoices.CANCELLED
    assert cancelled_history.message == (
        "Cancellation was requested and the run was force-stopped after timing out."
    )
    assert cancelled_history.completed_on is not None

    # The hung node itself is still reported as timed out.
    cancelled_node_history.refresh_from_db()
    assert cancelled_node_history.status == HistoryStatusChoices.ERROR
    assert cancelled_node_history.message == error_message
    assert cancelled_node_history.completed_on == cancelled_history.completed_on

    timed_out_history.refresh_from_db()
    assert timed_out_history.status == HistoryStatusChoices.ERROR
    assert timed_out_history.message == error_message
    assert timed_out_history.completed_on == cancelled_history.completed_on

    running_history.refresh_from_db()
    assert running_history.status == HistoryStatusChoices.STARTED
    assert running_history.completed_on is None


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db
def test_mark_failure_for_timed_out_history_rechecks_rows_at_write_time(
    data_fixture,
):
    """
    The sweep reads the timed-out runs, then writes. Anything that resolves or
    receives a cancellation request in between must win: the writes are guarded
    on the row still being `STARTED`, and the cancellation flag is re-read at
    update time rather than taken from the snapshot.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history_handler = AutomationHistoryHandler()

    with freeze_time("2026-04-16 12:00:00"):
        completed_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
        )
        cancelled_before_write_history = (
            data_fixture.create_automation_workflow_history(
                workflow=workflow,
                status=HistoryStatusChoices.STARTED,
            )
        )
        cancelled_between_writes_history = (
            data_fixture.create_automation_workflow_history(
                workflow=workflow,
                status=HistoryStatusChoices.STARTED,
            )
        )
        timed_out_history = data_fixture.create_automation_workflow_history(
            workflow=workflow,
            status=HistoryStatusChoices.STARTED,
        )

    real_update = QuerySet.update
    sweep_writes = 0
    racing = False

    def racing_update(queryset, *args, **kwargs):
        """
        Runs concurrent writers just before each of the sweep's workflow
        history updates, i.e. after its snapshot was taken.
        """

        nonlocal sweep_writes, racing
        if queryset.model is AutomationWorkflowHistory and not racing:
            sweep_writes += 1
            racing = True
            try:
                if sweep_writes == 1:
                    # Before the cancelled write: the dispatch-done handler
                    # finishes one run and a user cancels another.
                    AutomationWorkflowHistory.objects.filter(
                        id=completed_history.id,
                        status=HistoryStatusChoices.STARTED,
                    ).update(
                        status=HistoryStatusChoices.SUCCESS,
                        completed_on=timezone.now(),
                    )
                    history_handler.request_workflow_history_cancellation(
                        cancelled_before_write_history, user
                    )
                elif sweep_writes == 2:
                    # Between the cancelled and the errored write.
                    history_handler.request_workflow_history_cancellation(
                        cancelled_between_writes_history, user
                    )
            finally:
                racing = False
        return real_update(queryset, *args, **kwargs)

    with (
        freeze_time("2026-04-16 13:00:01"),
        patch.object(QuerySet, "update", racing_update),
    ):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    assert sweep_writes == 2

    # The run that completed after the snapshot keeps its real outcome.
    completed_history.refresh_from_db()
    assert completed_history.status == HistoryStatusChoices.SUCCESS
    assert completed_history.message == ""

    # The cancellation requested after the snapshot is honoured right away.
    cancelled_before_write_history.refresh_from_db()
    assert cancelled_before_write_history.status == HistoryStatusChoices.CANCELLED
    assert cancelled_before_write_history.message == (
        "Cancellation was requested and the run was force-stopped after timing out."
    )
    assert cancelled_before_write_history.cancellation_requested_by == user

    # A request landing between the two writes matches neither, so the run is
    # left running with its request intact and resolved by the next sweep.
    cancelled_between_writes_history.refresh_from_db()
    assert cancelled_between_writes_history.status == HistoryStatusChoices.STARTED
    assert cancelled_between_writes_history.cancellation_requested_on is not None

    timed_out_history.refresh_from_db()
    assert timed_out_history.status == HistoryStatusChoices.ERROR
    assert timed_out_history.message == (
        "This workflow took too long and was timed out."
    )

    with freeze_time("2026-04-16 14:00:01"):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    cancelled_between_writes_history.refresh_from_db()
    assert cancelled_between_writes_history.status == HistoryStatusChoices.CANCELLED
    assert cancelled_between_writes_history.cancellation_requested_by == user


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.AutomationWorkflowHandler.before_run")
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_unknown_exception(
    mock_start_workflow_celery_task, mock_before_run, data_fixture
):
    mock_before_run.side_effect = Exception("unexpected failure")

    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    AutomationWorkflowHandler().async_start_workflow(published_workflow)

    mock_start_workflow_celery_task.delay.assert_not_called()
    assert_history(
        original_workflow,
        1,
        "error",
        "Unknown exception: unexpected failure",
    )


@pytest.mark.django_db
def test_ensure_published_for_run_creates_new_clone(
    data_fixture, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow = AutomationWorkflowHandler()._ensure_published_for_run(
            workflow
        )

    # Ensure that the cloned workflow is a new workflow
    assert cloned_workflow.id != workflow.id
    assert cloned_workflow.automation.published_from == workflow
    assert cloned_workflow.state == WorkflowState.TEST_CLONE


@pytest.mark.django_db
def test_ensure_published_for_run_creates_new_after_workflow_update(
    data_fixture, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()

    handler = AutomationWorkflowHandler()

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow_1 = handler._ensure_published_for_run(workflow)

    # Set the dirty flag to trigger a new clone
    cache_key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)
    global_cache.update(cache_key, lambda _: True)

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow_2 = handler._ensure_published_for_run(workflow)

    # Because the workflow was updated, a new clone should be created
    assert cloned_workflow_1.id != cloned_workflow_2.id


@pytest.mark.django_db
def test_ensure_published_for_run_reuse_automation(
    data_fixture, django_capture_on_commit_callbacks
):
    """
    If a cloned automation exists and is still fresh (no edits to draft
    since publish), we should reuse it rather than creating a new clone.
    """

    workflow = data_fixture.create_automation_workflow()

    handler = AutomationWorkflowHandler()

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow = handler._ensure_published_for_run(workflow)

    with django_capture_on_commit_callbacks(execute=True):
        second_cloned_workflow = handler._ensure_published_for_run(workflow)

    assert cloned_workflow.automation_id == second_cloned_workflow.automation_id


@pytest.mark.django_db
def test_ensure_published_for_run_makes_a_new_clone_when_the_flag_is_gone(
    data_fixture,
    django_capture_on_commit_callbacks,
):
    """
    The flags expire. Without one, nothing tells whether the workflow changed since
    its last copy was made, so a new copy is tested rather than one that may be out
    of date.
    """

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow_1 = handler._ensure_published_for_run(workflow)

    # What an expired flag leaves behind.
    global_cache.invalidate(WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id))

    with django_capture_on_commit_callbacks(execute=True):
        cloned_workflow_2 = handler._ensure_published_for_run(workflow)

    assert cloned_workflow_1.id != cloned_workflow_2.id


@pytest.mark.django_db
def test_ensure_published_for_run_ignores_published_workflow_states(
    data_fixture, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with django_capture_on_commit_callbacks(execute=True):
        published_workflow = handler.publish(workflow)
    with django_capture_on_commit_callbacks(execute=True):
        clone = handler._ensure_published_for_run(workflow)
    with django_capture_on_commit_callbacks(execute=True):
        second_clone = handler._ensure_published_for_run(workflow)

    assert published_workflow.state == WorkflowState.LIVE
    assert clone.id != published_workflow.id
    assert clone.state == WorkflowState.TEST_CLONE
    assert clone.automation.published_from == workflow
    assert second_clone.id == clone.id

    handler.update_workflow(workflow, state=WorkflowState.PAUSED)
    published_workflow.refresh_from_db()

    with django_capture_on_commit_callbacks(execute=True):
        clone_after = handler._ensure_published_for_run(workflow)
    with django_capture_on_commit_callbacks(execute=True):
        second_clone_after = handler._ensure_published_for_run(workflow)

    assert published_workflow.state == WorkflowState.PAUSED
    assert clone_after.id == clone.id
    assert clone_after.id != published_workflow.id
    assert clone_after.state == WorkflowState.TEST_CLONE
    assert clone_after.automation.published_from == workflow
    assert second_clone_after.id == clone_after.id


@pytest.mark.django_db
def test_clear_old_history_preserves_old_live_automation_with_history(
    data_fixture,
):
    """
    When re-publishing, old live automations that have history entries
    pointing at them should not be deleted.
    """

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    published = handler.publish(workflow)
    published_automation = published.automation

    # Create a history entry pointing to the first published automation
    data_fixture.create_automation_workflow_history(
        original_workflow=workflow,
        workflow=published,
        status=HistoryStatusChoices.SUCCESS,
    )

    handler.publish(workflow)
    handler.publish(workflow)
    handler.clear_old_history()

    # The first automation shouldn't be deleted because it has history entries
    assert Automation.objects.filter(id=published_automation.id).exists()


@override_settings(
    AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES=100,
    AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=1,
)
@pytest.mark.django_db
def test_clear_old_history_deletes_orphaned_automations(data_fixture):
    """
    When history entries are cleaned up, any published automations
    that no longer have history entries pointing at them should be deleted.
    """

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with freeze_time("2026-04-20 11:00:00"):
        cloned_workflow = handler._ensure_published_for_run(workflow)

    clone_automation_id = cloned_workflow.automation_id

    handler.publish(workflow)

    with freeze_time("2026-04-20 12:00:00"):
        data_fixture.create_automation_workflow_history(
            original_workflow=workflow,
            workflow=cloned_workflow,
            status=HistoryStatusChoices.SUCCESS,
        )

    # 12 hours later but within 1 day, so history survives
    with freeze_time("2026-04-21 00:00:00"):
        handler.clear_old_history()

    assert Automation.objects.filter(id=clone_automation_id).exists()

    # 2 days later, so history should have been deleted, and the cloned
    # automation should be pruned as well.
    with freeze_time("2026-04-22 12:00:00"):
        handler.clear_old_history()

    assert not Automation.objects.filter(id=clone_automation_id).exists()


@pytest.mark.django_db
def test_clear_old_history_keeps_live_published_automation_when_newer_test_clone_exists(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    with freeze_time("2026-04-27 12:00:00"):
        published_workflow = handler.publish(workflow)
        test_clone_workflow = handler._ensure_published_for_run(workflow)

    assert test_clone_workflow.automation_id != published_workflow.automation_id
    assert test_clone_workflow.automation_id > published_workflow.automation_id

    with freeze_time("2026-04-27 12:01:00"):
        handler.clear_old_history()

    assert Automation.objects.filter(id=published_workflow.automation_id).exists()
    assert not Automation.objects.filter(id=test_clone_workflow.automation_id).exists()


@pytest.mark.django_db
def test_clear_old_history_keeps_a_paused_published_automation(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    published = handler.publish(workflow)
    handler.update_workflow(workflow, state=WorkflowState.PAUSED)

    handler.clear_old_history()

    assert Automation.objects.filter(id=published.automation_id).exists()
    assert (
        handler.get_published_workflow(workflow, with_cache=False).state
        == WorkflowState.PAUSED
    )


@pytest.mark.django_db
def test_clear_old_history_keeps_the_paused_copy_over_an_older_one_with_history(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    first = handler.publish(workflow)
    data_fixture.create_automation_workflow_history(
        original_workflow=workflow,
        workflow=first,
        status=HistoryStatusChoices.SUCCESS,
    )
    second = handler.publish(workflow)
    handler.update_workflow(workflow, state=WorkflowState.PAUSED)

    handler.clear_old_history()

    assert Automation.objects.filter(id=second.automation_id).exists()
    current = handler.get_published_workflow(workflow, with_cache=False)
    assert current.id == second.id
    assert current.state == WorkflowState.PAUSED


@pytest.mark.django_db
def test_clear_old_history_keeps_a_disabled_current_copy(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    published = handler.publish(workflow)
    AutomationWorkflow.objects.filter(id=published.id).update(
        state=WorkflowState.DISABLED
    )

    handler.clear_old_history()

    assert Automation.objects.filter(id=published.automation_id).exists()


@override_settings(AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30)
@pytest.mark.django_db(transaction=True)
def test_clear_old_history_killed_mid_pass_keeps_the_runs_it_already_deleted(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    node = workflow.get_trigger()
    old = timezone.now() - datetime.timedelta(days=60)
    runs = AutomationWorkflowHistory.objects.bulk_create(
        [
            AutomationWorkflowHistory(
                workflow=workflow,
                original_workflow=workflow,
                started_on=old - datetime.timedelta(minutes=i),
                completed_on=old,
                status=HistoryStatusChoices.SUCCESS,
                event_payload={"body": "x" * 1000},
            )
            for i in range(150)
        ]
    )
    node_histories = AutomationNodeHistory.objects.bulk_create(
        [
            AutomationNodeHistory(
                workflow_history=run,
                node=node,
                started_on=run.started_on,
                status=HistoryStatusChoices.SUCCESS,
            )
            for run in runs
        ]
    )
    AutomationNodeResult.objects.bulk_create(
        [
            AutomationNodeResult(node_history=nh, result={"v": 1})
            for nh in node_histories
        ]
    )

    deletes_on_runs = []

    def kill_on_second_run_delete(execute, sql, params, many, context):
        if sql.lstrip().startswith(
            'DELETE FROM "automation_automationworkflowhistory" '
        ):
            deletes_on_runs.append(sql)
            if len(deletes_on_runs) == 2:
                # What Celery raises in the worker when the soft time limit hits.
                raise SoftTimeLimitExceeded()
        return execute(sql, params, many, context)

    with connection.execute_wrapper(kill_on_second_run_delete):
        with pytest.raises(SoftTimeLimitExceeded):
            AutomationWorkflowHandler().clear_old_history(batch_size=50)

    # The first batch was committed before the second one was stopped.
    assert AutomationWorkflowHistory.objects.count() == 100
    assert AutomationNodeHistory.objects.count() == 100
    assert AutomationNodeResult.objects.count() == 100


@override_settings(
    AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30,
    AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES=2,
    AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS=2,
)
@pytest.mark.django_db
def test_clear_old_history_does_not_load_the_large_json_columns(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    node = workflow.get_trigger()
    now = timezone.now()
    runs = AutomationWorkflowHistory.objects.bulk_create(
        [
            AutomationWorkflowHistory(
                workflow=workflow,
                original_workflow=workflow,
                started_on=now - datetime.timedelta(days=days, minutes=i),
                completed_on=now - datetime.timedelta(days=days),
                status=HistoryStatusChoices.SUCCESS,
                event_payload={"body": "x" * 1000},
            )
            for days in (60, 5)
            for i in range(5)
        ]
    )
    node_histories = AutomationNodeHistory.objects.bulk_create(
        [
            AutomationNodeHistory(
                workflow_history=run,
                node=node,
                started_on=run.started_on,
                status=HistoryStatusChoices.SUCCESS,
            )
            for run in runs
        ]
    )
    AutomationNodeResult.objects.bulk_create(
        [
            AutomationNodeResult(node_history=nh, result={"v": 1})
            for nh in node_histories
        ]
    )

    with CaptureQueriesContext(connection) as ctx:
        AutomationWorkflowHandler().clear_old_history()

    # Both rules deleted runs: the age rule the 5 runs of 60 days ago, the count
    # rule 3 of the 5 runs of 5 days ago.
    newest_run_ids = {run.id for run in runs[5:7]}
    assert (
        set(AutomationWorkflowHistory.objects.values_list("id", flat=True))
        == newest_run_ids
    )
    assert AutomationNodeResult.objects.count() == 2

    queries_loading_json = [
        q["sql"]
        for q in ctx.captured_queries
        if '"automation_automationworkflowhistory"."event_payload"' in q["sql"]
        or '"automation_automationnoderesult"."result"' in q["sql"]
    ]
    assert queries_loading_json == []


def _create_finished_runs(workflow, started_ons, run_workflow=None):
    """
    Creates a finished run of `workflow` for each of the given start dates, each
    with a node history and a node result. `run_workflow` is the copy that ran,
    the workflow itself by default.
    """

    node = workflow.get_trigger()
    runs = AutomationWorkflowHistory.objects.bulk_create(
        [
            AutomationWorkflowHistory(
                workflow=run_workflow or workflow,
                original_workflow=workflow,
                started_on=started_on,
                completed_on=started_on,
                status=HistoryStatusChoices.SUCCESS,
            )
            for started_on in started_ons
        ]
    )
    node_histories = AutomationNodeHistory.objects.bulk_create(
        [
            AutomationNodeHistory(
                workflow_history=run,
                node=node,
                started_on=run.started_on,
                status=HistoryStatusChoices.SUCCESS,
            )
            for run in runs
        ]
    )
    AutomationNodeResult.objects.bulk_create(
        [
            AutomationNodeResult(node_history=nh, result={"v": 1})
            for nh in node_histories
        ]
    )
    return runs


@override_settings(AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30)
@pytest.mark.django_db
def test_clear_old_history_stopped_on_the_time_limit_is_finished_by_the_next_pass(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    old = timezone.now() - datetime.timedelta(days=60)
    _create_finished_runs(
        workflow, [old - datetime.timedelta(minutes=i) for i in range(5)]
    )

    AutomationWorkflowHandler().clear_old_history(time_limit=0, batch_size=2)

    assert AutomationWorkflowHistory.objects.count() == 3
    assert AutomationNodeHistory.objects.count() == 3
    assert AutomationNodeResult.objects.count() == 3

    AutomationWorkflowHandler().clear_old_history(batch_size=2)

    assert AutomationWorkflowHistory.objects.count() == 0
    assert AutomationNodeHistory.objects.count() == 0
    assert AutomationNodeResult.objects.count() == 0


def _create_runs_for_both_rules(data_fixture, count_a=4, count_b=6):
    """
    Workflow A has `count_a` runs that only the age rule deletes, workflow B has
    `count_b` runs of which the count rule deletes all but the 2 newest.
    """

    now = timezone.now()
    workflow_a = data_fixture.create_automation_workflow()
    _create_finished_runs(
        workflow_a,
        [now - datetime.timedelta(days=60, minutes=i) for i in range(count_a)],
    )
    workflow_b = data_fixture.create_automation_workflow()
    runs_b = _create_finished_runs(
        workflow_b,
        [now - datetime.timedelta(days=days) for days in range(3, 3 + count_b)],
    )
    return workflow_a, workflow_b, runs_b


@override_settings(
    AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30,
    AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES=2,
    AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS=2,
)
@pytest.mark.django_db
def test_clear_old_history_gives_both_rules_a_batch_when_the_time_limit_runs_out(
    data_fixture,
):
    workflow_a, workflow_b, runs_b = _create_runs_for_both_rules(data_fixture)

    AutomationWorkflowHandler().clear_old_history(time_limit=0, batch_size=2)

    assert (
        AutomationWorkflowHistory.objects.filter(original_workflow=workflow_a).count()
        == 2
    )
    assert (
        AutomationWorkflowHistory.objects.filter(original_workflow=workflow_b).count()
        == 4
    )

    AutomationWorkflowHandler().clear_old_history()

    assert not AutomationWorkflowHistory.objects.filter(
        original_workflow=workflow_a
    ).exists()
    assert set(
        AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow_b
        ).values_list("id", flat=True)
    ) == {run.id for run in runs_b[:2]}


@override_settings(AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30)
@pytest.mark.django_db
def test_clear_old_history_stopped_on_the_time_limit_keeps_the_copies_with_runs(
    data_fixture,
):
    handler = AutomationWorkflowHandler()

    with freeze_time("2026-04-27 12:00:00"):
        workflow = data_fixture.create_automation_workflow()
        test_clone_automation, _ = handler._clone_workflow(
            workflow, WorkflowState.TEST_CLONE
        )
        test_clone_workflow = test_clone_automation.workflows.first()
        old = timezone.now() - datetime.timedelta(days=60)
        _create_finished_runs(
            workflow,
            [old - datetime.timedelta(minutes=i) for i in range(5)],
            run_workflow=test_clone_workflow,
        )
        published_1 = handler.publish(workflow)
        published_2 = handler.publish(workflow)
        published_3 = handler.publish(workflow)

    # Later than the grace period of a newly created test clone.
    with freeze_time("2026-04-27 12:01:00"):
        handler.clear_old_history(time_limit=0, batch_size=2)

    assert not AutomationWorkflow.objects_and_trash.filter(
        id__in=[published_1.id, published_2.id]
    ).exists()
    assert handler.get_published_workflow(workflow, with_cache=False) == published_3
    # The test clone still has runs the pass didn't get to, so it is kept.
    assert (
        AutomationWorkflowHistory.objects.filter(workflow=test_clone_workflow).count()
        == 3
    )
    assert Automation.objects.filter(id=test_clone_automation.id).exists()

    with freeze_time("2026-04-27 12:01:00"):
        handler.clear_old_history()

    assert not Automation.objects.filter(id=test_clone_automation.id).exists()
    assert handler.get_published_workflow(workflow, with_cache=False) == published_3


@override_settings(
    AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS=30,
    AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES=2,
    AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS=2,
)
@pytest.mark.django_db
@patch(f"{HANDLER_MODULE}.logger")
def test_clear_old_history_logs_what_each_pass_deleted(mock_logger, data_fixture):
    # The age rule has 3 runs to delete and the count rule 5, so that the second
    # pass deletes a different number for each and the message can't have the two
    # the wrong way round.
    _create_runs_for_both_rules(data_fixture, count_a=3, count_b=7)

    AutomationWorkflowHandler().clear_old_history(time_limit=0, batch_size=2)

    mock_logger.info.assert_called_once_with(
        "Automation history cleanup deleted 2 runs older than 30 days and 2 runs "
        "over the limit of 2 per workflow. It stopped on its time budget and may "
        "have left runs, the next pass continues where it left off."
    )

    mock_logger.reset_mock()
    AutomationWorkflowHandler().clear_old_history()

    mock_logger.info.assert_called_once_with(
        "Automation history cleanup deleted 1 runs older than 30 days and 3 runs "
        "over the limit of 2 per workflow."
    )


@pytest.mark.django_db
@patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task")
def test_async_start_workflow_test_run_creates_test_clone(
    mock_start_workflow_celery_task, data_fixture, django_capture_on_commit_callbacks
):
    """
    When async_start_workflow is called, it should call the celery task
    using a history that is based on a cloned workflow, not the draft.
    """

    workflow = data_fixture.create_automation_workflow()

    with django_capture_on_commit_callbacks(execute=True):
        AutomationWorkflowHandler().async_start_workflow(workflow)

    history = workflow.workflow_histories.get()

    # History's workflow should be a clone, not the draft
    assert history.original_workflow == workflow
    assert history.is_test_run is True
    assert history.workflow_id != workflow.id
    assert history.workflow.automation.published_from == workflow
    assert history.workflow.state == WorkflowState.TEST_CLONE

    mock_start_workflow_celery_task.delay.assert_called_once_with(
        history.workflow_id, history.id
    )


@pytest.mark.django_db
def test_async_start_workflow_records_who_triggered_it(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    published = AutomationWorkflowHandler().publish(workflow)

    with patch(
        "baserow.contrib.automation.workflows.handler.start_workflow_celery_task"
    ):
        AutomationWorkflowHandler().async_start_workflow(published, triggered_by=user)

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.triggered_by_id == user.id


@pytest.mark.django_db
def test_async_start_workflow_records_the_trigger_on_a_refused_run(data_fixture):
    """The rate limited branch writes its own history row; it names the user too."""

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    published = AutomationWorkflowHandler().publish(workflow)

    with patch.object(
        AutomationWorkflowHandler,
        "before_run",
        side_effect=AutomationWorkflowRateLimited("too fast"),
    ):
        AutomationWorkflowHandler().async_start_workflow(published, triggered_by=user)

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.status == "error"
    assert history.triggered_by_id == user.id


def _fire_rows_created_event(workflow, table):
    trigger = workflow.get_trigger()
    service = trigger.service.specific
    trigger.get_type().on_event(
        service.get_type().model_class.objects.filter(table=table),
        [{"id": 1, "order": "1.00000000000000000000"}],
    )


@pytest.mark.django_db
def test_a_test_run_waiting_for_its_event_records_who_started_it(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    workflow = data_fixture.create_automation_workflow(
        user,
        automation=data_fixture.create_automation_application(
            workspace=table.database.workspace
        ),
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={"table": table},
    )

    with patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task"):
        AutomationWorkflowHandler().toggle_test_run(
            workflow, simulate_until_node=None, triggered_by=user
        )
        assert not AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow
        ).exists()

        _fire_rows_created_event(workflow, table)

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.is_test_run is True
    assert history.triggered_by_id == user.id
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None


@pytest.mark.django_db
def test_a_simulation_waiting_for_its_event_records_who_started_it(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    workflow = data_fixture.create_automation_workflow(
        user,
        automation=data_fixture.create_automation_application(
            workspace=table.database.workspace
        ),
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={"table": table},
    )

    with patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task"):
        AutomationWorkflowHandler().toggle_test_run(
            workflow, simulate_until_node=workflow.get_trigger(), triggered_by=user
        )
        assert not AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow
        ).exists()

        _fire_rows_created_event(workflow, table)

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.simulate_until_node_id == workflow.get_trigger().id
    assert history.triggered_by_id == user.id
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None


@pytest.mark.django_db
def test_cancelling_a_waiting_test_run_forgets_who_started_it(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user, trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )
    handler = AutomationWorkflowHandler()

    handler.toggle_test_run(workflow, simulate_until_node=None, triggered_by=user)
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id == user.id

    handler.toggle_test_run(workflow, simulate_until_node=None)
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None
    assert handler.get_test_run_triggered_by(workflow) is None


@pytest.mark.django_db
def test_a_waiting_test_run_whose_starter_was_deleted_records_nobody(data_fixture):
    user = data_fixture.create_user()
    starter = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user, trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )

    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=None, triggered_by=starter
    )
    starter.delete()
    workflow.refresh_from_db()

    assert AutomationWorkflowHandler().get_test_run_triggered_by(workflow) is None


@pytest.mark.django_db
def test_opening_the_test_run_window_through_an_update_records_who_opened_it(
    data_fixture,
):
    first = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=first)
    second = data_fixture.create_user(workspace=workspace)
    automation = data_fixture.create_automation_application(workspace=workspace)
    table = data_fixture.create_database_table(
        database=data_fixture.create_database_application(workspace=workspace)
    )
    workflow = data_fixture.create_automation_workflow(
        first,
        automation=automation,
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={"table": table},
    )

    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=None, triggered_by=first
    )
    UpdateAutomationWorkflowActionType.do(first, workflow.id, {"allow_test_run": False})
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None

    UpdateAutomationWorkflowActionType.do(second, workflow.id, {"allow_test_run": True})
    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id == second.id

    with patch(f"{WORKFLOWS_MODULE}.handler.start_workflow_celery_task"):
        _fire_rows_created_event(workflow, table)

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.triggered_by_id == second.id


@pytest.mark.django_db
def test_resetting_temporary_states_forgets_the_starter_type(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user, trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )
    workflow.test_run_triggered_by_id = 1
    workflow.test_run_triggered_by_type = "core.Token"
    workflow.save()

    AutomationWorkflowHandler().reset_workflow_temporary_states(workflow)

    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None
    assert workflow.test_run_triggered_by_type == UserSubjectType.type


@pytest.mark.django_db
def test_scheduling_a_test_run_without_a_starter_forgets_an_earlier_one(
    data_fixture,
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user, trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type
    )
    handler = AutomationWorkflowHandler()
    workflow.test_run_triggered_by_id = user.id
    workflow.save()

    handler.set_workflow_temporary_states(workflow)

    workflow.refresh_from_db()
    assert workflow.test_run_triggered_by_id is None


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undoing_an_unrelated_update_keeps_the_test_run_starter(data_fixture):
    first = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=first)
    session_id = "undo-keeps-starter"
    second = data_fixture.create_user(workspace=workspace, session_id=session_id)
    automation = data_fixture.create_automation_application(workspace=workspace)
    workflow = data_fixture.create_automation_workflow(
        first,
        automation=automation,
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
    )
    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=None, triggered_by=first
    )

    UpdateAutomationWorkflowActionType.do(second, workflow.id, {"name": "Renamed"})
    ActionHandler.undo(
        second, [UpdateAutomationWorkflowActionType.scope(automation.id)], session_id
    )

    workflow.refresh_from_db()
    assert workflow.name != "Renamed"
    assert workflow.test_run_triggered_by_id == first.id


@pytest.mark.django_db(transaction=True)
def test_publishing_leaves_the_draft_dirty_flag_alone(data_fixture):

    workflow = data_fixture.create_automation_workflow()
    dirty_key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)
    global_cache.update(dirty_key, lambda _: True)

    with pytest.raises(RuntimeError):
        with transaction.atomic():
            AutomationWorkflowHandler().publish(workflow)
            raise RuntimeError("refused")

    assert global_cache.get(dirty_key, default=False) is True

    with transaction.atomic():
        AutomationWorkflowHandler().publish(workflow)

    # Publishing doesn't make a test clone, so the draft stays dirty for it.
    assert global_cache.get(dirty_key, default=False) is True


@pytest.mark.django_db(transaction=True)
def test_a_draft_edit_during_a_publication_gives_the_next_test_run_a_new_clone(
    data_fixture,
):

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with transaction.atomic():
        old_clone = handler._ensure_published_for_run(workflow)

    with transaction.atomic():
        handler.publish(workflow)
        # A draft edit from another request lands after the live copy was made,
        # before the publication commits.
        global_cache.update(
            WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id), lambda _: True
        )

    with transaction.atomic():
        assert handler._ensure_published_for_run(workflow).id != old_clone.id


@pytest.mark.django_db
def test_a_state_change_waits_for_a_publication_in_progress(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    AutomationWorkflowHandler().publish(workflow)

    with CaptureQueriesContext(connection) as queries:
        AutomationWorkflowHandler().update_workflow(
            workflow, state=WorkflowState.PAUSED
        )

    # Publishing locks the same row, so the change waits for it.
    locks = [
        query["sql"]
        for query in queries.captured_queries
        if "FOR UPDATE" in query["sql"]
    ]
    assert len(locks) == 1
    assert f'"automation_automationworkflow"."id" = {workflow.id}' in locks[0]
    assert AutomationWorkflowHandler().get_state(workflow, with_cache=False) == (
        WorkflowState.PAUSED
    )


@pytest.mark.django_db
def test_get_state_reports_draft_without_a_published_version(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()

    assert handler.get_state(workflow) == WorkflowState.DRAFT

    annotated = handler.annotate_published_workflow_data(
        AutomationWorkflow.objects.filter(id=workflow.id)
    ).get()
    with CaptureQueriesContext(connection) as queries:
        assert handler.get_state(annotated) == WorkflowState.DRAFT
    assert len(queries) == 0


@pytest.mark.django_db
def test_update_workflow_description(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    assert workflow.description == ""

    AutomationWorkflowHandler().update_workflow(
        workflow, description="Sends the **weekly** report"
    )

    workflow.refresh_from_db()
    assert workflow.description == "Sends the **weekly** report"


@pytest.mark.django_db
def test_export_and_import_workflow_keeps_the_description(data_fixture):
    workflow = data_fixture.create_automation_workflow(
        description="Sends the weekly report"
    )

    exported = AutomationWorkflowHandler().export_workflow(workflow)
    assert exported["description"] == "Sends the weekly report"

    imported = AutomationWorkflowHandler().import_workflow_only(
        workflow.automation, exported, {}
    )

    assert imported.description == "Sends the weekly report"


@pytest.mark.django_db
def test_import_workflow_without_a_description(data_fixture):
    automation = data_fixture.create_automation_application()

    workflow = AutomationWorkflowHandler().import_workflow_only(
        automation,
        {"name": "new workflow", "id": 1, "order": 88, "state": "draft"},
        {},
    )

    assert workflow.description == ""


@pytest.mark.django_db
@pytest.mark.parametrize("state", WorkflowState.values)
@pytest.mark.parametrize(
    "flags,external",
    [
        ({}, True),
        ({"is_user_template": True}, True),
        ({"exclude_sensitive_data": False}, True),
        ({"is_duplicate": True}, False),
        ({"is_publishing": True}, False),
        ({"is_template": True, "is_duplicate": True}, False),
    ],
)
def test_import_workflow_resets_external_state(data_fixture, state, flags, external):
    """External workflows start as drafts while internal copies preserve their state."""

    workflow = data_fixture.create_automation_workflow(state=state)
    handler = AutomationWorkflowHandler()
    config = ImportExportConfig(include_permission_data=False, **flags)
    exported = handler.export_workflow(workflow, import_export_config=config)

    imported = handler.import_workflow(
        workflow.automation, exported, {"integrations": {}}, import_export_config=config
    )

    assert imported.state == (WorkflowState.DRAFT if external else state)
    workflow.refresh_from_db()
    assert workflow.state == state


@pytest.mark.django_db
def test_duplicate_workflow_keeps_the_description_and_node_notes(data_fixture):
    workflow = data_fixture.create_automation_workflow(
        description="Sends the weekly report"
    )
    trigger = workflow.get_trigger()
    trigger.note = "Runs on every new row"
    trigger.save()

    workflow_clone = AutomationWorkflowHandler().duplicate_workflow(workflow)

    assert workflow_clone.description == "Sends the weekly report"
    assert workflow_clone.get_trigger().note == "Runs on every new row"


@pytest.mark.django_db
def test_publish_keeps_the_description_and_node_notes(data_fixture):
    workflow = data_fixture.create_automation_workflow(
        description="Sends the weekly report"
    )
    trigger = workflow.get_trigger()
    trigger.note = "Runs on every new row"
    trigger.save()

    published_workflow = AutomationWorkflowHandler().publish(workflow)

    assert published_workflow.description == "Sends the weekly report"
    assert published_workflow.get_trigger().note == "Runs on every new row"


@pytest.mark.django_db
def test_import_workflow_cuts_a_description_that_is_too_long(data_fixture):
    automation = data_fixture.create_automation_application()

    workflow = AutomationWorkflowHandler().import_workflow_only(
        automation,
        {
            "name": "new workflow",
            "description": "a" * (WORKFLOW_DESCRIPTION_MAX_LEN + 50),
            "id": 1,
            "order": 88,
            "state": "draft",
        },
        {},
    )

    assert workflow.description == "a" * WORKFLOW_DESCRIPTION_MAX_LEN


HTTP_TRIGGER_REQUEST = {
    "method": "POST",
    "headers": {},
    "query_params": {},
    "body": {"order": 1},
    "raw_body": '{"order": 1}',
    "remote_addr": "",
    "user_agent": "",
}


def _start_test_run(workflow):
    workflow.refresh_from_db()
    workflow.allow_test_run_until = timezone.now() + datetime.timedelta(minutes=5)
    workflow.save(update_fields=["allow_test_run_until"])
    # A missing flag counts as an edit, so the test run makes a fresh copy.
    global_cache.invalidate(WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id))


@pytest.mark.django_db
def test_test_run_after_publishing_keeps_the_http_trigger_url_on_the_live_version(
    data_fixture,
):
    trigger = data_fixture.create_core_http_trigger_node()
    workflow = trigger.workflow
    uid = trigger.service.uid
    service_type = service_type_registry.get("http_trigger")
    AutomationWorkflowHandler().publish(workflow)

    _start_test_run(workflow)
    _, test_history = service_type.process_webhook_request(
        uid, dict(HTTP_TRIGGER_REQUEST), simulate=True
    )
    assert test_history.workflow.state == WorkflowState.TEST_CLONE

    service, history = service_type.process_webhook_request(
        uid, dict(HTTP_TRIGGER_REQUEST), simulate=False
    )

    assert history is not None
    assert history.workflow.state == WorkflowState.LIVE
    assert service.automation_workflow_node.workflow.state == WorkflowState.LIVE


@pytest.mark.django_db
def test_test_run_after_publishing_keeps_the_inbound_email_on_the_live_version(
    data_fixture,
):
    trigger = data_fixture.create_core_inbound_email_trigger_node()
    workflow = trigger.workflow
    token = trigger.service.token
    service_type = service_type_registry.get("email_trigger")
    AutomationWorkflowHandler().publish(workflow)

    _start_test_run(workflow)
    service_type.process_inbound_email(
        token, InboundEmail(rcpt_to=f"test-{token}@example.com"), simulate=True
    )

    with patch.object(
        service_type, "on_event", wraps=service_type.on_event
    ) as on_event:
        service_type.process_inbound_email(
            token, InboundEmail(rcpt_to=f"{token}@example.com"), simulate=False
        )

    (services, _), _ = on_event.call_args
    assert services[0].automation_workflow_node.workflow.state == WorkflowState.LIVE


def _make_test_run_copy_share_the_address(workflow, **address):
    """
    Recreates what an earlier version left behind: a test run's copy, newer than
    the live version, whose trigger kept the draft's address and was made public.
    """

    cloned_automation, _ = AutomationWorkflowHandler()._clone_workflow(
        workflow, WorkflowState.TEST_CLONE
    )
    service = cloned_automation.workflows.first().get_trigger().service.specific
    for field, value in address.items():
        setattr(service, field, value)
    service.is_public = True
    service.save()


@pytest.mark.django_db
def test_published_http_trigger_ignores_a_test_run_copy_sharing_its_url(
    data_fixture,
):
    trigger = data_fixture.create_core_http_trigger_node()
    workflow = trigger.workflow
    uid = trigger.service.uid
    service_type = service_type_registry.get("http_trigger")
    AutomationWorkflowHandler().publish(workflow)
    _make_test_run_copy_share_the_address(workflow, uid=uid)

    service, history = service_type.process_webhook_request(
        uid, dict(HTTP_TRIGGER_REQUEST), simulate=False
    )

    assert service.automation_workflow_node.workflow.state == WorkflowState.LIVE
    assert history.workflow.state == WorkflowState.LIVE


@pytest.mark.django_db
def test_published_email_trigger_ignores_a_test_run_copy_sharing_its_address(
    data_fixture,
):
    trigger = data_fixture.create_core_inbound_email_trigger_node()
    workflow = trigger.workflow
    token = trigger.service.token
    service_type = service_type_registry.get("email_trigger")
    AutomationWorkflowHandler().publish(workflow)
    _make_test_run_copy_share_the_address(workflow, token=token)

    with patch.object(
        service_type, "on_event", wraps=service_type.on_event
    ) as on_event:
        service_type.process_inbound_email(
            token, InboundEmail(rcpt_to=f"{token}@example.com"), simulate=False
        )

    (services, _), _ = on_event.call_args
    assert services[0].automation_workflow_node.workflow.state == WorkflowState.LIVE


@pytest.mark.django_db
@pytest.mark.parametrize(
    "create_trigger,address",
    [
        ("create_core_http_trigger_node", "uid"),
        ("create_core_inbound_email_trigger_node", "token"),
    ],
)
def test_test_run_clone_gets_a_private_address_without_changing_publication(
    data_fixture, create_trigger, address
):
    """Only the test clone gets a new private address; live publication keeps it."""

    trigger = getattr(data_fixture, create_trigger)()
    workflow = trigger.workflow
    original_address = getattr(trigger.service.specific, address)
    handler = AutomationWorkflowHandler()

    test_automation, _ = handler._clone_workflow(workflow, WorkflowState.TEST_CLONE)
    test_service = test_automation.workflows.first().get_trigger().service.specific
    assert test_service.is_public is False
    assert getattr(test_service, address) != original_address

    published = handler.publish(workflow)
    live_service = published.get_trigger().service.specific
    assert live_service.is_public is True
    assert getattr(live_service, address) == original_address


@pytest.mark.django_db
def test_only_publication_activates_a_periodic_trigger(data_fixture):
    """A test clone executes on demand; only the live version is scheduled."""

    trigger = data_fixture.create_core_periodic_trigger_node(
        service_kwargs={"interval": PERIODIC_INTERVAL_DAY, "hour": 12, "minute": 0}
    )
    cloned_automation, _ = AutomationWorkflowHandler()._clone_workflow(
        trigger.workflow, WorkflowState.TEST_CLONE
    )
    service = cloned_automation.workflows.first().get_trigger().service.specific
    assert service.next_run_at is None

    published = AutomationWorkflowHandler().publish(trigger.workflow)
    assert published.get_trigger().service.specific.next_run_at is not None


@pytest.mark.django_db
def test_ensure_published_for_run_refreshes_a_locally_cached_dirty_flag(
    data_fixture, django_capture_on_commit_callbacks
):
    """An edit from another process must invalidate a locally cached clean flag."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with django_capture_on_commit_callbacks(execute=True):
        first_clone = handler._ensure_published_for_run(workflow)
    key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)
    assert global_cache.get(key) is False

    # Another process marks the draft dirty without changing this local cache.
    cache.set(global_cache._get_versioned_cache_key(key), True)

    with django_capture_on_commit_callbacks(execute=True):
        second_clone = handler._ensure_published_for_run(workflow)
    assert second_clone.id != first_clone.id


@pytest.mark.django_db(transaction=True)
def test_mark_workflow_changed_waits_for_commit(data_fixture):
    """An uncommitted edit must not invalidate a reusable clone."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with transaction.atomic():
        clone = handler._ensure_published_for_run(workflow)
    key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)

    with transaction.atomic():
        handler.mark_workflow_changed(workflow.id)
        assert global_cache.get(key, default=True) is False

    assert global_cache.get(key, default=True) is True
    with transaction.atomic():
        assert handler._ensure_published_for_run(workflow).id != clone.id


@pytest.mark.django_db(transaction=True)
def test_mark_workflow_changed_is_discarded_on_rollback(data_fixture):
    """A rolled-back edit leaves the previous clone reusable."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with transaction.atomic():
        clone = handler._ensure_published_for_run(workflow)

    with pytest.raises(RuntimeError), transaction.atomic():
        handler.mark_workflow_changed(workflow.id)
        raise RuntimeError("rollback")

    with transaction.atomic():
        assert handler._ensure_published_for_run(workflow).id == clone.id


@pytest.mark.django_db(transaction=True)
def test_rolled_back_test_clone_does_not_mark_the_workflow_clean(data_fixture):
    """A clone that never commits cannot make an earlier clone reusable."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with transaction.atomic():
        old_clone = handler._ensure_published_for_run(workflow)
    handler.mark_workflow_changed(workflow.id)
    key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)

    with pytest.raises(RuntimeError), transaction.atomic():
        discarded_clone = handler._ensure_published_for_run(workflow)
        assert global_cache.get(key, default=True) is True
        raise RuntimeError("rollback")

    assert not AutomationWorkflow.objects.filter(id=discarded_clone.id).exists()
    assert global_cache.get(key, default=True) is True
    with transaction.atomic():
        assert handler._ensure_published_for_run(workflow).id != old_clone.id


@pytest.mark.django_db(transaction=True)
def test_committing_test_clone_preserves_a_concurrent_invalidation(data_fixture):
    """Cleaning a clone must not erase a newer invalidation token."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)

    with transaction.atomic():
        clone = handler._ensure_published_for_run(workflow)
        # Simulate another process committing an edit before this clone commits.
        global_cache.invalidate(key)

    assert global_cache.get(key, default=True) is True
    with transaction.atomic():
        assert handler._ensure_published_for_run(workflow).id != clone.id


@pytest.mark.django_db(transaction=True)
def test_edit_and_test_clone_in_one_transaction_stays_dirty(data_fixture):
    """An edit's earlier commit callback wins over a later clone-clean callback."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)

    with transaction.atomic():
        old_clone = handler._ensure_published_for_run(workflow)
    with transaction.atomic():
        handler.mark_workflow_changed(workflow.id)
        new_clone = handler._ensure_published_for_run(workflow)
        assert new_clone.id != old_clone.id

    assert global_cache.get(key, default=True) is True


@pytest.mark.django_db(transaction=True)
def test_rolled_back_savepoint_does_not_make_the_test_clone_dirty(data_fixture):
    """A discarded invalidation must not force a clone in the outer transaction."""

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    with transaction.atomic():
        clone = handler._ensure_published_for_run(workflow)

    with transaction.atomic():
        with pytest.raises(RuntimeError), transaction.atomic():
            handler.mark_workflow_changed(workflow.id)
            raise RuntimeError("rollback savepoint")
        assert handler._ensure_published_for_run(workflow).id == clone.id


@pytest.mark.django_db(transaction=True)
def test_test_cloner_waits_for_the_source_transaction_to_finish(data_fixture):
    """A competing cloner waits for SQL commit/rollback, beyond the method return."""

    import threading

    from django.db import close_old_connections

    workflow = data_fixture.create_automation_workflow()
    handler = AutomationWorkflowHandler()
    ready = threading.Event()
    finished = threading.Event()
    results = []
    errors = []

    def clone_in_worker():
        close_old_connections()
        ready.set()
        try:
            with transaction.atomic():
                results.append(handler._ensure_published_for_run(workflow).id)
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()
            finished.set()

    worker = threading.Thread(target=clone_in_worker, daemon=True)
    try:
        with transaction.atomic():
            discarded_clone = handler._ensure_published_for_run(workflow)
            worker.start()
            assert ready.wait(timeout=5)
            assert not finished.wait(timeout=0.2)
            transaction.set_rollback(True)
    finally:
        if worker.ident is not None:
            worker.join(timeout=5)

    assert not worker.is_alive()
    assert errors == []
    assert len(results) == 1
    assert results[0] != discarded_clone.id
    assert not AutomationWorkflow.objects.filter(id=discarded_clone.id).exists()


@pytest.mark.django_db(transaction=True)
def test_a_row_event_starts_a_test_run_waiting_for_it(data_fixture):
    """
    The row triggers start the workflow from a commit hook, where no transaction
    is open, and the copy made for the test run locks the workflow row.
    """

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        user=user, application=automation
    )
    workflow = data_fixture.create_automation_workflow(
        user=user,
        automation=automation,
        trigger_type="local_baserow_rows_created",
        trigger_service_kwargs={"table": table, "integration": integration},
    )
    handler = AutomationWorkflowHandler()

    with transaction.atomic():
        handler.set_workflow_temporary_states(workflow, triggered_by=user)

    with transaction.atomic():
        RowHandler().create_rows(user, table, [{}])

    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.is_test_run is True
    assert history.workflow.state == WorkflowState.TEST_CLONE
    workflow.refresh_from_db()
    assert workflow.allow_test_run_until is None
