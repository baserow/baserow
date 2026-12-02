import json
from io import BytesIO

import pytest

from baserow.contrib.automation.application_types import AutomationApplicationType
from baserow.contrib.automation.models import Automation
from baserow.contrib.automation.nodes.models import (
    AutomationNode,
    LocalBaserowCreateRowActionNode,
    LocalBaserowRowsCreatedTriggerNode,
)
from baserow.contrib.database.fields.models import Field
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig

SAMPLE_WORKFLOW_IMPORT_REFERENCE = {
    "id": 1,
    "name": "Sample automation",
    "order": 1,
    "type": "automation",
    "integrations": [
        {
            "id": 1,
            "name": "Local Baserow",
            "order": "1.00000000000000000000",
            "type": "local_baserow",
            "authorized_user": "test@baserow.io",
        }
    ],
    "workflows": [
        {
            "id": 1,
            "name": "Sample workflow",
            "order": 1,
            "state": "draft",
            "nodes": [
                {
                    "id": 1,
                    "type": "local_baserow_rows_created",
                    "workflow_id": 1,
                    "service": {
                        "id": 549,
                        "integration_id": 1,
                        "type": "local_baserow_rows_created",
                        "table_id": 705,
                    },
                },
                {
                    "id": 2,
                    "type": "local_baserow_create_row",
                    "workflow_id": 1,
                    "service": {
                        "id": 550,
                        "integration_id": 1,
                        "type": "local_baserow_upsert_row",
                        "table_id": 123,
                        "row_id": "",
                        "field_mappings": [
                            {
                                "field_id": 123,
                                "value": "get('previous_node.1.0.field_123')",
                                "enabled": True,
                            },
                            {"field_id": 6826, "value": "", "enabled": False},
                            {"field_id": 6831, "value": "", "enabled": False},
                        ],
                    },
                },
            ],
            "graph": {"0": 1, "1": {"next": {"": [2]}}, "2": {}},
        }
    ],
}


@pytest.mark.django_db
def test_automation_export_serialized(data_fixture):
    user = data_fixture.create_user(email="test@baserow.io")
    automation = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(user, automation=automation)
    trigger = workflow.get_trigger()
    integration = trigger.service.specific.integration
    first_action = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, service_kwargs={"integration": integration}
    )
    serialized = AutomationApplicationType().export_serialized(
        automation, ImportExportConfig(include_permission_data=True)
    )
    serialized = json.loads(json.dumps(serialized))

    reference = {
        "id": automation.id,
        "name": automation.name,
        "order": automation.order,
        "type": "automation",
        "integrations": [
            {
                "id": integration.id,
                "name": integration.name,
                "order": str(integration.order),
                "type": "local_baserow",
                "authorized_subject_type": None,
                "authorized_subject_id": None,
            }
        ],
        "workflows": [
            {
                "id": workflow.id,
                "name": workflow.name,
                "description": "",
                "order": workflow.order,
                "state": workflow.state,
                "notification_recipient_emails": [],
                "nodes": [
                    {
                        "id": trigger.id,
                        "label": trigger.label,
                        "note": "",
                        "type": "local_baserow_rows_created",
                        "workflow_id": trigger.workflow_id,
                        "on_failure": "stop",
                        "max_retries": 2,
                        "retry_condition": {
                            "formula": "",
                            "mode": "simple",
                            "version": "0.1",
                        },
                        "service": {
                            "id": trigger.service_id,
                            "integration_id": trigger.service.specific.integration_id,
                            "type": "local_baserow_rows_created",
                            "table_id": trigger.service.specific.table_id,
                            "sample_data": None,
                        },
                    },
                    {
                        "id": first_action.id,
                        "label": first_action.label,
                        "note": "",
                        "type": "local_baserow_create_row",
                        "workflow_id": first_action.workflow_id,
                        "on_failure": "stop",
                        "max_retries": 2,
                        "retry_condition": {
                            "formula": "",
                            "mode": "simple",
                            "version": "0.1",
                        },
                        "service": {
                            "id": first_action.service_id,
                            "integration_id": first_action.service.specific.integration_id,
                            "type": "local_baserow_upsert_row",
                            "table_id": first_action.service.specific.table_id,
                            "row_id": {
                                "formula": "",
                                "mode": "simple",
                                "version": "0.1",
                            },
                            "field_mappings": [],
                            "sample_data": None,
                        },
                    },
                ],
                "graph": {
                    "0": trigger.id,
                    str(trigger.id): {"next": {"": [first_action.id]}},
                    str(first_action.id): {},
                },
            }
        ],
    }

    assert serialized == reference


@pytest.mark.django_db
def test_automation_init_application(data_fixture):
    user = data_fixture.create_user()
    automation = data_fixture.create_automation_application(
        name="Automation", user=user
    )

    assert automation.workflows.count() == 0
    assert automation.integrations.count() == 0

    AutomationApplicationType().init_application(user, automation)

    assert automation.workflows.count() == 1
    assert automation.integrations.count() == 1


@pytest.mark.django_db
def test_automation_application_import(data_fixture):
    user = data_fixture.create_user(email="test@baserow.io")
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    text_field = data_fixture.create_text_field(table=table)

    id_mapping = {
        "database_tables": {123: table.id},
        "database_fields": {123: text_field.id},
    }

    serialized = SAMPLE_WORKFLOW_IMPORT_REFERENCE.copy()
    automation = AutomationApplicationType().import_serialized(
        workspace,
        serialized,
        ImportExportConfig(include_permission_data=True),
        id_mapping,
    )

    assert automation.id != serialized["id"]

    assert automation.integrations.count() == 1
    first_integration = automation.integrations.first().specific
    assert first_integration.authorized_subject == user

    assert automation.workflows.count() == 1
    workflow = automation.workflows.first()

    assert workflow.automation_workflow_nodes.count() == 2
    [trigger, action_node] = workflow.automation_workflow_nodes.order_by("id")

    assert isinstance(trigger.specific, LocalBaserowRowsCreatedTriggerNode)

    create_row_node = action_node.specific
    assert isinstance(create_row_node, LocalBaserowCreateRowActionNode)

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["local_baserow_create_row"]}},
            "local_baserow_create_row": {},
        }
    )

    # Make sure the table/integration migrated properly.
    create_row_service = create_row_node.service.specific
    assert create_row_service.table_id == table.id
    assert create_row_service.integration.id == first_integration.id

    # Make sure the field mappings have migrated.
    create_row_mapping = create_row_service.field_mappings.get(enabled=True)
    assert create_row_mapping.field_id == text_field.id
    assert (
        create_row_mapping.value["formula"]
        == f"get('previous_node.{trigger.id}.0.field_{text_field.id}')"
    )


@pytest.mark.django_db
def test_automation_application_import_initializes_integrations_mapping(data_fixture):
    workspace = data_fixture.create_workspace()
    id_mapping = {}

    AutomationApplicationType().import_serialized(
        workspace,
        {
            "id": 1,
            "name": "Sample automation",
            "order": 1,
            "type": "automation",
            "integrations": [],
            "workflows": [],
        },
        ImportExportConfig(include_permission_data=True),
        id_mapping,
    )

    assert id_mapping["integrations"] == {}


@pytest.mark.django_db
def test_automation_application_import_with_node_referencing_trashed_integration(
    data_fixture,
):
    from baserow.core.trash.handler import TrashHandler

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    automation = data_fixture.create_automation_application(workspace=workspace)
    workflow = data_fixture.create_automation_workflow(user=user, automation=automation)
    integration = automation.integrations.first().specific

    # Trash the integration; the trigger's service keeps its dangling reference.
    TrashHandler.trash(user, workspace, automation, integration)

    config = ImportExportConfig(include_permission_data=True)
    serialized = AutomationApplicationType().export_serialized(automation, config)
    serialized = json.loads(json.dumps(serialized))

    imported = AutomationApplicationType().import_serialized(
        workspace, serialized, config, {}
    )

    imported_workflow = imported.workflows.get(name=workflow.name)
    imported_trigger = imported_workflow.automation_workflow_nodes.get().specific
    # The trashed integration belongs to the source automation, so the copy's
    # service must not reference it.
    assert imported_trigger.service.integration_id is None


@pytest.mark.django_db
def test_fetch_workflows_to_serialize_without_user(data_fixture):
    workflow = data_fixture.create_automation_workflow(name="test")

    workflows = AutomationApplicationType().fetch_workflows_to_serialize(
        workflow.automation,
        None,
    )

    assert workflows == [workflow]


@pytest.mark.django_db
def test_fetch_workflows_to_serialize_with_user(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(name="test", user=user)

    workflows = AutomationApplicationType().fetch_workflows_to_serialize(
        workflow.automation,
        user,
    )

    assert workflows == [workflow]


@pytest.mark.django_db
def test_enhance_queryset(data_fixture, django_assert_num_queries):
    user = data_fixture.create_user()
    recipient = data_fixture.create_user()

    # Create two automations with 2 workflows each
    workflow_1 = data_fixture.create_automation_workflow(user=user)
    workflow_1.notification_recipients.add(recipient)
    workflow_2 = data_fixture.create_automation_workflow(
        automation=workflow_1.automation, user=user
    )
    workflow_2.notification_recipients.add(recipient)

    workflow_3 = data_fixture.create_automation_workflow(user=user)
    workflow_3.notification_recipients.add(recipient)
    workflow_4 = data_fixture.create_automation_workflow(
        automation=workflow_3.automation, user=user
    )
    workflow_4.notification_recipients.add(recipient)

    # query 1: fetch all automations
    # query 2: fetch all workflows for automation 1
    # query 3: fetch all workflows for automation 2
    # query 4-7: fetch notification recipients for each workflow
    expected_queries = 7
    with django_assert_num_queries(expected_queries):
        [
            sorted(recipient.id for recipient in workflow.notification_recipients.all())
            for automation in Automation.objects.all()
            for workflow in automation.workflows.all()
        ]

    queryset = AutomationApplicationType().enhance_queryset(Automation.objects.all())

    # query 1: fetch all automations
    # query 2: fetch all workflows
    # query 3: fetch all notification recipients for prefetched workflows
    # query 4: fetch all nodes with their services for prefetched workflows
    expected_queries = 4
    with django_assert_num_queries(expected_queries):
        [
            sorted(recipient.id for recipient in workflow.notification_recipients.all())
            for automation in queryset
            for workflow in automation.workflows.all()
        ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "config_values,expected_untrusted",
    [
        ({}, True),
        ({"is_user_template": True}, True),
        ({"is_user_template": True, "is_duplicate": True}, False),
        ({"is_user_template": True, "is_publishing": True}, False),
        ({"is_user_template": True, "is_template": True}, False),
        ({"is_duplicate": True}, False),
        ({"is_publishing": True}, False),
        ({"is_template": True}, False),
    ],
)
@pytest.mark.parametrize("already_untrusted", [False, True])
def test_automation_content_trust_export_import(
    data_fixture, config_values, expected_untrusted, already_untrusted
):
    """Empty external copies stay trusted; internal copies preserve existing restrictions."""

    automation = data_fixture.create_automation_application()
    workflow = data_fixture.create_automation_workflow(
        automation=automation, untrusted_content=already_untrusted
    )
    config = ImportExportConfig(include_permission_data=False, **config_values)
    is_external = expected_untrusted
    expected_untrusted = already_untrusted and not expected_untrusted
    application_type = AutomationApplicationType()
    serialized = application_type.export_serialized(automation, config)
    if is_external:
        # An external import detects it again, so the file never carries it.
        assert "untrusted_content" not in serialized["workflows"][0]
    else:
        assert serialized["workflows"][0]["untrusted_content"] is already_untrusted
    workflow.refresh_from_db()
    assert workflow.untrusted_content is already_untrusted

    imported = application_type.import_serialized(
        automation.workspace, serialized, config, {}
    )
    imported.refresh_from_db()
    assert imported.workflows.get().untrusted_content is expected_untrusted


@pytest.mark.django_db
@pytest.mark.parametrize("serialized_flag", [None, False, True])
def test_external_automation_import_without_code_stays_trusted(
    data_fixture, serialized_flag
):
    """Applications without custom code do not require content consent."""

    automation = data_fixture.create_automation_application()
    data_fixture.create_automation_workflow(automation=automation)
    application_type = AutomationApplicationType()
    config = ImportExportConfig(include_permission_data=False)
    serialized = application_type.export_serialized(automation, config)
    if serialized_flag is None:
        assert "untrusted_content" not in serialized["workflows"][0]
    else:
        serialized["workflows"][0]["untrusted_content"] = serialized_flag
    imported = application_type.import_serialized(
        automation.workspace, serialized, config, {}
    )
    assert imported.workflows.get().untrusted_content is False


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_automation_import_without_the_database_clears_the_references_to_it(
    data_fixture, use_tmp_media_root
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    data_fixture.create_text_field(table=table, name="Name", primary=True)
    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    workflow = data_fixture.create_automation_workflow(user, automation=automation)
    data_fixture.create_local_baserow_create_row_action_node(
        user=user, workflow=workflow, service_kwargs={"table": table}
    )

    [imported_automation] = data_fixture.export_and_import_workspace_applications(
        [database, automation], application_ids=[automation.id]
    )

    # The source table still exists on this instance, in another workspace.
    tables = {
        node.service.specific.table_id
        for node in AutomationNode.objects.filter(
            workflow__automation_id=imported_automation.id
        )
        if hasattr(node.service.specific, "table_id")
    }
    assert tables == {None}


@pytest.mark.django_db(transaction=True)
def test_automation_workspace_import_remaps_node_output_field_ids(data_fixture):
    """
    A formula reading a field from an earlier node's output keeps pointing at that
    field once the workspace is imported, whatever the shape of the output: a list
    of rows (read with `*` or a row index), a single row or an iterator item.
    """

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="Source")
    field = data_fixture.create_text_field(table=table, name="Name", primary=True)
    target = data_fixture.create_database_table(database=database, name="Target")
    columns = {
        name: data_fixture.create_text_field(table=target, name=name)
        for name in ["all", "first", "single", "item"]
    }

    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        application=automation, user=user
    )
    workflow = data_fixture.create_automation_workflow(user, automation=automation)
    trigger = workflow.get_trigger()
    list_rows = data_fixture.create_automation_node(
        workflow=workflow,
        label="list rows",
        type="local_baserow_list_rows",
        service=data_fixture.create_local_baserow_list_rows_service(
            integration=integration, table=table
        ),
        reference_node=trigger,
    )
    get_row = data_fixture.create_local_baserow_get_row_action_node(
        workflow=workflow,
        label="get row",
        service=data_fixture.create_local_baserow_get_row_service(
            integration=integration, table=table, row_id="1"
        ),
        reference_node=list_rows,
    )
    create_row = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow,
        label="create row",
        service=data_fixture.create_local_baserow_upsert_row_service(
            integration=integration, table=target
        ),
        reference_node=get_row,
    )

    iterator = data_fixture.create_core_iterator_action_node(
        workflow=workflow,
        label="iterator",
        service=data_fixture.create_core_iterator_service(
            source=f"get('previous_node.{list_rows.id}')"
        ),
        reference_node=create_row,
    )
    item_row = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow,
        label="item row",
        service=data_fixture.create_local_baserow_upsert_row_service(
            integration=integration, table=target
        ),
        reference_node=iterator,
        position="child",
    )

    column = field.db_column
    formulas = {
        "all": f"join(get('previous_node.{list_rows.id}.*.{column}'),',')",
        "first": f"get('previous_node.{list_rows.id}.0.{column}')",
        "single": f"get('previous_node.{get_row.id}.{column}')",
    }
    for name, formula in formulas.items():
        create_row.service.specific.field_mappings.create(
            field=columns[name], value=formula
        )
    item_row.service.specific.field_mappings.create(
        field=columns["item"],
        value=f"get('current_iteration.{iterator.id}.item.{column}')",
    )

    config = ImportExportConfig(include_permission_data=False)
    imported_workspace = data_fixture.create_workspace(user=user)
    handler = CoreHandler()
    exported = handler.export_workspace_applications(workspace, BytesIO(), config)
    handler.import_applications_to_workspace(
        imported_workspace, exported, BytesIO(), config, None
    )

    new_field = Field.objects.get(
        table__database__workspace=imported_workspace, table__name="Source"
    )
    assert new_field.id != field.id

    new_workflow = imported_workspace.application_set.get(
        automation__isnull=False
    ).automation.workflows.get()
    nodes = {
        node.label: node.specific
        for node in new_workflow.automation_workflow_nodes.exclude(label="")
    }
    new_list_rows = nodes["list rows"]
    new_get_row = nodes["get row"]
    new_iterator = nodes["iterator"]
    new_column = new_field.db_column

    assert {
        mapping.field.name: mapping.value["formula"]
        for mapping in nodes["create row"].service.specific.field_mappings.all()
    } == {
        "all": f"join(get('previous_node.{new_list_rows.id}.*.{new_column}'),',')",
        "first": f"get('previous_node.{new_list_rows.id}.0.{new_column}')",
        "single": f"get('previous_node.{new_get_row.id}.{new_column}')",
    }
    assert nodes["item row"].service.specific.field_mappings.get().value["formula"] == (
        f"get('current_iteration.{new_iterator.id}.item.{new_column}')"
    )
