from datetime import timedelta
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.utils import timezone

import pytest

from baserow.contrib.automation.workflows.constants import WorkflowState


@pytest.mark.once_per_day_in_ci
def test_0013_apply_previous_node_ids_forwards(migrator):
    migrate_from = [
        ("automation", "0012_get_list_aggregate_rows_nodes"),
        ("integrations", "0016_coresmtpemailservice_smtpintegration"),
    ]
    migrate_to = [
        ("automation", "0013_apply_previous_node_ids"),
    ]

    old_state = migrator.migrate(migrate_from)

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Automation = old_state.apps.get_model("automation", "Automation")
    AutomationWorkflow = old_state.apps.get_model("automation", "AutomationWorkflow")
    LocalBaserowGetRowActionNode = old_state.apps.get_model(
        "automation", "LocalBaserowGetRowActionNode"
    )
    LocalBaserowRowsCreated = old_state.apps.get_model(
        "integrations", "LocalBaserowRowsCreated"
    )
    LocalBaserowGetRow = old_state.apps.get_model("integrations", "LocalBaserowGetRow")
    LocalBaserowRowsCreatedTriggerNode = old_state.apps.get_model(
        "automation", "LocalBaserowRowsCreatedTriggerNode"
    )

    workspace = Workspace.objects.create(name="Workspace")
    automation = Automation.objects.create(
        order=1,
        name="Automation",
        workspace=workspace,
        content_type=ContentType.objects.get(
            app_label="automation", model="automation"
        ),
    )
    workflow = AutomationWorkflow.objects.create(
        order=1,
        name="Workflow",
        automation=automation,
    )
    trigger = LocalBaserowRowsCreatedTriggerNode.objects.create(
        order=1,
        previous_node_id=None,
        workflow=workflow,
        service=LocalBaserowRowsCreated.objects.create(
            content_type=ContentType.objects.get_for_model(LocalBaserowRowsCreated)
        ),
        content_type=ContentType.objects.get_for_model(
            LocalBaserowRowsCreatedTriggerNode
        ),
    )
    assert trigger.previous_node_id is None
    node1 = LocalBaserowGetRowActionNode.objects.create(
        order=2,
        previous_node_id=None,
        workflow=workflow,
        service=LocalBaserowGetRow.objects.create(
            content_type=ContentType.objects.get_for_model(LocalBaserowGetRow)
        ),
        content_type=ContentType.objects.get_for_model(LocalBaserowGetRowActionNode),
    )
    assert node1.previous_node_id is None
    node2 = LocalBaserowGetRowActionNode.objects.create(
        order=3,
        previous_node_id=None,
        workflow=workflow,
        service=LocalBaserowGetRow.objects.create(
            content_type=ContentType.objects.get_for_model(LocalBaserowGetRow)
        ),
        content_type=ContentType.objects.get_for_model(LocalBaserowGetRowActionNode),
    )
    assert node2.previous_node_id is None
    node3 = LocalBaserowGetRowActionNode.objects.create(
        order=4,
        previous_node_id=None,
        workflow=workflow,
        service=LocalBaserowGetRow.objects.create(
            content_type=ContentType.objects.get_for_model(LocalBaserowGetRow)
        ),
        content_type=ContentType.objects.get_for_model(LocalBaserowGetRowActionNode),
    )
    assert node3.previous_node_id is None

    new_state = migrator.migrate(migrate_to)

    AutomationNode = new_state.apps.get_model("automation", "AutomationNode")

    trigger = AutomationNode.objects.get(id=trigger.id)
    assert trigger.previous_node_id is None

    node1 = AutomationNode.objects.get(id=node1.id)
    assert node1.previous_node_id == trigger.id

    node2 = AutomationNode.objects.get(id=node2.id)
    assert node2.previous_node_id == node1.id

    node3 = AutomationNode.objects.get(id=node3.id)
    assert node3.previous_node_id == node2.id


@pytest.mark.once_per_day_in_ci
@pytest.mark.parametrize(
    "paused,disabled_on,published,expected_state",
    [
        # If paused, state should be paused.
        (True, False, True, WorkflowState.PAUSED),
        # If published and not disabled/paused, state should be live.
        (False, False, True, WorkflowState.LIVE),
        # If disabled, paused/published should be ignored, and state should
        # always be disabled.
        (False, True, False, WorkflowState.DISABLED),
        (False, True, True, WorkflowState.DISABLED),
        (True, True, False, WorkflowState.DISABLED),
        (True, True, True, WorkflowState.DISABLED),
    ],
)
def test_0015_forwards_fill_state_paused(
    migrator, paused, disabled_on, published, expected_state
):
    """
    0015 removes the disabled_on, paused, and published fields and replaces
    them with a new state field. This migration ensures that the state field
    is correctly back-filled for existing workflows.
    """

    migrate_from = [
        ("automation", "0014_automationworkflowhistory"),
        ("integrations", "0016_coresmtpemailservice_smtpintegration"),
    ]
    migrate_to = [
        ("automation", "0015_remove_automationworkflow_disabled_on_and_more"),
    ]

    old_state = migrator.migrate(migrate_from)

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Automation = old_state.apps.get_model("automation", "Automation")
    AutomationWorkflow = old_state.apps.get_model("automation", "AutomationWorkflow")

    workspace = Workspace.objects.create(name="Workspace")
    automation = Automation.objects.create(
        order=1,
        name="Automation",
        workspace=workspace,
        content_type=ContentType.objects.get(
            app_label="automation", model="automation"
        ),
    )

    disabled_on = timezone.now() - timedelta(seconds=1) if disabled_on else None
    workflow = AutomationWorkflow.objects.create(
        order=1,
        name="Workflow",
        automation=automation,
        paused=paused,
        disabled_on=disabled_on,
        published=published,
    )

    # Run the migration
    new_state = migrator.migrate(migrate_to)

    AutomationWorkflow = new_state.apps.get_model("automation", "AutomationWorkflow")
    updated_workflow = AutomationWorkflow.objects.get(id=workflow.id)

    # The migrated/updated workflow's state should be populated
    # with the correct value (not the default, which is 'draft').
    assert updated_workflow.state == expected_state


@pytest.mark.once_per_day_in_ci
@pytest.mark.parametrize("interrupt", [False, True])
def test_0047_release_test_run_copy_trigger_addresses(migrator, interrupt):
    """Repair multiple batches and resume without changing committed addresses."""
    migrate_from = [
        ("automation", "0046_node_history_read_table_ids"),
        ("integrations", "0046_mcpserverintegration_enabled"),
    ]
    migrate_to = [
        ("automation", "0047_release_test_run_copy_trigger_addresses"),
    ]

    old_state = migrator.migrate(migrate_from)

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Automation = old_state.apps.get_model("automation", "Automation")
    AutomationWorkflow = old_state.apps.get_model("automation", "AutomationWorkflow")

    workspace = Workspace.objects.create(name="Workspace")
    automation_content_type = ContentType.objects.get(
        app_label="automation", model="automation"
    )

    def create_trigger(state, node_model_name, service_model_name, **service_kwargs):
        automation = Automation.objects.create(
            order=1,
            name="Automation",
            workspace=workspace,
            content_type=automation_content_type,
        )
        workflow = AutomationWorkflow.objects.create(
            order=1, name="Workflow", automation=automation, state=state
        )
        service_model = old_state.apps.get_model("integrations", service_model_name)
        node_model = old_state.apps.get_model("automation", node_model_name)
        service = service_model.objects.create(
            content_type=ContentType.objects.get_for_model(service_model),
            **service_kwargs,
        )
        node_model.objects.create(
            workflow=workflow,
            service=service,
            content_type=ContentType.objects.get_for_model(node_model),
        )
        return service

    uid = uuid4()
    live_http = create_trigger(
        WorkflowState.LIVE,
        "CoreHTTPTriggerNode",
        "CoreHTTPTriggerService",
        uid=uid,
        is_public=True,
    )
    copy_http = create_trigger(
        WorkflowState.TEST_CLONE,
        "CoreHTTPTriggerNode",
        "CoreHTTPTriggerService",
        uid=uid,
        is_public=True,
    )
    second_copy_http = create_trigger(
        WorkflowState.TEST_CLONE,
        "CoreHTTPTriggerNode",
        "CoreHTTPTriggerService",
        uid=uid,
        is_public=True,
    )
    private_http = create_trigger(
        WorkflowState.TEST_CLONE,
        "CoreHTTPTriggerNode",
        "CoreHTTPTriggerService",
        uid=uid,
        is_public=False,
    )
    token = "a" * 32
    live_email = create_trigger(
        WorkflowState.LIVE,
        "CoreInboundEmailTriggerNode",
        "CoreInboundEmailTriggerService",
        token=token,
        is_public=True,
    )
    copy_email = create_trigger(
        WorkflowState.TEST_CLONE,
        "CoreInboundEmailTriggerNode",
        "CoreInboundEmailTriggerService",
        token=token,
        is_public=True,
    )
    migration = import_module(
        "baserow.contrib.automation.migrations."
        "0047_release_test_run_copy_trigger_addresses"
    )
    committed_uid = uuid4()
    with patch.object(migration, "BATCH_SIZE", 1):
        if interrupt:
            with (
                patch.object(
                    migration.uuid,
                    "uuid4",
                    side_effect=[committed_uid, RuntimeError("stop")],
                ),
                pytest.raises(RuntimeError, match="stop"),
            ):
                migrator.migrate(migrate_to)
            copy_http.refresh_from_db()
            second_copy_http.refresh_from_db()
            assert (copy_http.uid, copy_http.is_public) == (committed_uid, False)
            assert (second_copy_http.uid, second_copy_http.is_public) == (uid, True)
        new_state = migrator.migrate(migrate_to)

    HTTPTrigger = new_state.apps.get_model("integrations", "CoreHTTPTriggerService")
    EmailTrigger = new_state.apps.get_model(
        "integrations", "CoreInboundEmailTriggerService"
    )

    live_http = HTTPTrigger.objects.get(id=live_http.id)
    assert (live_http.uid, live_http.is_public) == (uid, True)
    copy_http = HTTPTrigger.objects.get(id=copy_http.id)
    assert copy_http.uid != uid
    assert copy_http.is_public is False

    live_email = EmailTrigger.objects.get(id=live_email.id)
    assert (live_email.token, live_email.is_public) == (token, True)
    copy_email = EmailTrigger.objects.get(id=copy_email.id)
    assert copy_email.token != token
    assert copy_email.is_public is False

    second_copy_http = HTTPTrigger.objects.get(id=second_copy_http.id)
    assert second_copy_http.uid != uid
    assert second_copy_http.is_public is False
    private_http = HTTPTrigger.objects.get(id=private_http.id)
    assert (private_http.uid, private_http.is_public) == (uid, False)
    if interrupt:
        assert copy_http.uid == committed_uid

    # Re-running the repair must not generate any more addresses.
    with (
        patch.object(migration.uuid, "uuid4") as generate_uid,
        patch.object(migration.secrets, "token_hex") as generate_token,
        connection.schema_editor() as schema_editor,
    ):
        migration.release_test_run_copy_trigger_addresses(new_state.apps, schema_editor)
    generate_uid.assert_not_called()
    generate_token.assert_not_called()
