"""
How the workspace integrations an application uses travel when it's copied:
publishing, workspace exports and templates give the copy integrations of its
own, while duplicates and snapshots stay in the workspace and keep referring to
them.
"""

from copy import deepcopy
from io import BytesIO

import pytest

from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.builder.data_sources.models import DataSource
from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.contrib.dashboard.data_sources.models import DashboardDataSource
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig
from baserow.core.snapshots.handler import SnapshotHandler
from baserow.core.utils import Progress

FILE = ImportExportConfig(include_permission_data=False)
TEMPLATE = ImportExportConfig(
    include_permission_data=False, is_duplicate=True, is_template=True
)


def _workspace_integration(data_fixture, workspace, user):
    return data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace),
        authorized_user=user,
        name="Shared",
    )


def _builder_using(data_fixture, workspace, integration):
    builder = data_fixture.create_builder_application(workspace=workspace, order=1)
    data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=data_fixture.create_builder_page(builder=builder),
        integration=integration,
    )
    return builder


def _data_source_integration_id(builder_id):
    (data_source,) = DataSource.objects.filter(page__builder_id=builder_id)
    return data_source.service.integration_id


@pytest.mark.django_db
@pytest.mark.parametrize("restricted", [False, True])
def test_publishing_a_builder_copies_its_workspace_integrations(
    data_fixture, restricted
):
    """Published builders retain a working copy even for restricted integrations."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    builder = _builder_using(data_fixture, workspace, integration)
    if restricted:
        from baserow.core.integrations.usage_permissions import (
            IntegrationUsagePermissionsHandler,
        )

        IntegrationUsagePermissionsHandler.set(
            integration, [{"subject_type": "auth.User", "subject_id": user.id}]
        )
    domain = data_fixture.create_builder_custom_domain(builder=builder)

    published_builder = DomainHandler().publish(domain).published_to

    # A published copy has no workspace to read the original from.
    (copy,) = published_builder.integrations.all()
    assert copy.id != integration.id
    assert copy.name == "Shared"
    assert _data_source_integration_id(published_builder.id) == copy.id
    # Publishing keeps who the integration reads as, like for the builder's own.
    assert copy.specific.authorized_subject_id == user.id


@pytest.mark.django_db
def test_duplicating_a_builder_keeps_its_workspace_integrations(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    builder = _builder_using(data_fixture, workspace, integration)

    duplicated = CoreHandler().duplicate_application(user, builder)

    assert not duplicated.integrations.exists()
    assert _data_source_integration_id(duplicated.id) == integration.id


@pytest.mark.django_db
def test_a_builder_snapshot_and_its_restore_keep_its_workspace_integrations(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    builder = _builder_using(data_fixture, workspace, integration)
    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=builder, name="snap", created_by=user
    )

    SnapshotHandler().perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()

    # The snapshot has no workspace, but still refers to the integration.
    assert _data_source_integration_id(snapshot.snapshot_to_application_id) == (
        integration.id
    )

    restored = SnapshotHandler().perform_restore(snapshot, Progress(total=100))

    assert not restored.integrations.exists()
    assert _data_source_integration_id(restored.id) == integration.id


@pytest.mark.django_db
def test_a_workspace_export_copies_the_workspace_integrations_of_a_builder(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    _builder_using(data_fixture, workspace, integration)
    core_handler = CoreHandler()

    (exported_builder,) = core_handler.export_workspace_applications(
        workspace, BytesIO(), FILE
    )

    assert [i["id"] for i in exported_builder["integrations"]] == [integration.id]

    # Even into its own workspace, the import gets a copy of its own.
    for target in [data_fixture.create_workspace(user=user), workspace]:
        (imported,), _ = core_handler.import_applications_to_workspace(
            target, [deepcopy(exported_builder)], BytesIO(), FILE, None
        )

        (copy,) = imported.integrations.all()
        assert copy.id != integration.id
        assert _data_source_integration_id(imported.id) == copy.id


@pytest.mark.django_db
def test_a_template_gets_copies_of_the_workspace_integrations_it_was_written_with(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    _builder_using(data_fixture, workspace, integration)
    core_handler = CoreHandler()
    # Templates are written by a workspace export.
    exported = core_handler.export_workspace_applications(workspace, BytesIO(), FILE)

    (installed,), _ = core_handler.import_applications_to_workspace(
        data_fixture.create_workspace(user=user), exported, BytesIO(), TEMPLATE, None
    )

    (copy,) = installed.integrations.all()
    assert _data_source_integration_id(installed.id) == copy.id


@pytest.mark.django_db
@pytest.mark.parametrize("config", [FILE, TEMPLATE], ids=["file", "template"])
def test_external_import_drops_a_workspace_integration_it_does_not_carry(
    data_fixture, config
):
    """Even a colliding ID in the destination workspace must not be reused."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    builder = _builder_using(data_fixture, workspace, integration)
    # Written on another installation, the id names whatever has it here.
    serialized = builder.get_type().export_serialized(
        builder, ImportExportConfig(include_permission_data=False, is_duplicate=True)
    )

    (installed,), _ = CoreHandler().import_applications_to_workspace(
        workspace, [serialized], BytesIO(), config, None
    )

    assert _data_source_integration_id(installed.id) is None


def _workflow_using(data_fixture, workspace, integration):
    automation = data_fixture.create_automation_application(workspace=workspace)
    workflow = data_fixture.create_automation_workflow(automation=automation)
    data_fixture.create_automation_node(
        workflow=workflow,
        type="local_baserow_list_rows",
        reference_node_id=workflow.get_trigger().id,
        service_kwargs={"integration": integration},
    )
    return workflow


def _list_rows_integration(workflow):
    (node,) = [
        node
        for node in AutomationNodeHandler().get_nodes(workflow=workflow)
        if node.get_type().type == "local_baserow_list_rows"
    ]
    return node.service.integration


@pytest.mark.django_db
def test_publishing_a_workflow_copies_its_workspace_integrations(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    workflow = _workflow_using(data_fixture, workspace, integration)

    published_workflow = AutomationWorkflowHandler().publish(workflow)

    copy = _list_rows_integration(published_workflow)
    assert copy.id != integration.id
    assert copy.application_id == published_workflow.automation_id
    assert copy.specific.authorized_subject_id == user.id


@pytest.mark.django_db
def test_publishing_ignores_an_integration_id_in_sample_data(data_fixture):
    workspace = data_fixture.create_workspace(user=data_fixture.create_user())
    # Publishing it would fail, as the identity it acts as is trashed.
    not_used = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace),
        authorized_identity=data_fixture.create_identity(
            workspace=workspace, trashed=True
        ),
    )
    workflow = data_fixture.create_automation_workflow(
        automation=data_fixture.create_automation_application(workspace=workspace),
        trigger_type="http_trigger",
        # The body of the request the trigger was tested with.
        trigger_service_kwargs={
            "sample_data": {"data": {"body": {"integration_id": not_used.id}}}
        },
    )

    published_workflow = AutomationWorkflowHandler().publish(workflow)

    assert (
        published_workflow.automation.integrations.count()
        == workflow.automation.integrations.count()
    )


@pytest.mark.django_db
def test_duplicating_an_automation_keeps_its_workspace_integrations(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    workflow = _workflow_using(data_fixture, workspace, integration)

    duplicated = CoreHandler().duplicate_application(user, workflow.automation)

    assert _list_rows_integration(duplicated.workflows.get()).id == integration.id


def _dashboard_using(data_fixture, workspace, integration):
    dashboard = data_fixture.create_dashboard_application(workspace=workspace)
    data_fixture.create_dashboard_local_baserow_aggregate_rows_data_source(
        dashboard=dashboard, integration=integration
    )
    return dashboard


@pytest.mark.django_db
def test_duplicating_a_dashboard_keeps_its_workspace_integrations(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    dashboard = _dashboard_using(data_fixture, workspace, integration)

    duplicated = CoreHandler().duplicate_application(user, dashboard)

    (data_source,) = DashboardDataSource.objects.filter(dashboard=duplicated)
    assert data_source.service.integration_id == integration.id


@pytest.mark.django_db
def test_a_workspace_export_copies_the_workspace_integrations_of_a_dashboard(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    _dashboard_using(data_fixture, workspace, integration)
    core_handler = CoreHandler()

    exported = core_handler.export_workspace_applications(workspace, BytesIO(), FILE)
    (imported,), _ = core_handler.import_applications_to_workspace(
        data_fixture.create_workspace(user=user), exported, BytesIO(), FILE, None
    )

    (copy,) = imported.integrations.all()
    (data_source,) = DashboardDataSource.objects.filter(dashboard=imported)
    assert copy.id != integration.id
    assert data_source.service.integration_id == copy.id


@pytest.mark.django_db
def test_partial_workflow_export_collects_only_typed_references(data_fixture):
    """Only services in the selected workflow count, never arbitrary JSON keys."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    shared = data_fixture.create_shared_application(workspace=workspace)
    used = data_fixture.create_local_baserow_integration(
        application=shared, authorized_user=user
    )
    unrelated = data_fixture.create_local_baserow_integration(
        application=shared, authorized_user=user
    )
    automation = data_fixture.create_automation_application(workspace=workspace)
    selected = data_fixture.create_automation_workflow(
        automation=automation, trigger_type="manual"
    )
    other = data_fixture.create_automation_workflow(
        automation=automation, trigger_type="manual"
    )
    for workflow, integration in [
        (selected, used),
        (selected, used),
        (other, unrelated),
    ]:
        data_fixture.create_automation_node(
            workflow=workflow,
            type="local_baserow_list_rows",
            reference_node_id=workflow.get_trigger().id,
            service_kwargs={"integration": integration},
        )
    # Notes are JSON too, but they do not declare service dependencies.
    trigger = selected.get_trigger()
    trigger.note = {
        "type": "doc",
        "attrs": {"integration_id": unrelated.id},
        "content": [],
    }
    trigger.save(update_fields=["note"])

    exported = automation.get_type().export_serialized(
        automation, FILE, workflows=[selected]
    )

    assert [item["id"] for item in exported["integrations"]] == [used.id]
    assert len(exported["workflows"]) == 1


@pytest.mark.django_db
def test_agent_trigger_exports_its_referenced_integration(data_fixture):
    """An exported service reference is collected regardless of its consumer."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = _workspace_integration(data_fixture, workspace, user)
    agent = data_fixture.create_agent_application(workspace=workspace)
    data_fixture.create_agent_trigger(
        agent=agent,
        service=data_fixture.create_local_baserow_rows_created_service(
            integration=integration
        ),
    )

    exported = agent.get_type().export_serialized(agent, FILE)

    assert [item["id"] for item in exported["integrations"]] == [integration.id]
    assert exported["triggers"][0]["service"]["integration_id"] == integration.id
    assert len(exported["triggers"]) == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "copy_kind", ["builder", "automation", "dashboard", "page", "workflow", "node"]
)
@pytest.mark.parametrize("restricted_resource", ["identity", "integration"])
@pytest.mark.parametrize("allowed", [False, True])
def test_copy_checks_shared_integration_association_policy(
    data_fixture, copy_kind, restricted_resource, allowed
):
    """New copied consumers require delegation; the original stays configured."""
    from baserow.contrib.automation.nodes.service import AutomationNodeService
    from baserow.contrib.automation.workflows.service import AutomationWorkflowService
    from baserow.contrib.builder.pages.service import PageService
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )
    from baserow.core.integrations.usage_permissions import (
        IntegrationUsagePermissionsHandler,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace),
        authorized_identity=identity,
    )
    policy_handler, owner = (
        (IdentityUsagePermissionsHandler, identity)
        if restricted_resource == "identity"
        else (IntegrationUsagePermissionsHandler, integration)
    )
    policy_handler.set(
        owner,
        [
            {
                "subject_type": "auth.User",
                "subject_id": member.id if allowed else admin.id,
            }
        ],
    )

    if copy_kind in {"builder", "page"}:
        application = _builder_using(data_fixture, workspace, integration)
        original_service = DataSource.objects.get(page__builder=application).service
        if copy_kind == "builder":
            copied = CoreHandler().duplicate_application(member, application)
            copied_integration_id = _data_source_integration_id(copied.id)
        else:
            page = application.page_set.get(shared=False)
            copied = PageService().duplicate_page(member, page)
            copied_integration_id = DataSource.objects.get(
                page=copied
            ).service.integration_id
    elif copy_kind == "dashboard":
        application = _dashboard_using(data_fixture, workspace, integration)
        original_service = DashboardDataSource.objects.get(
            dashboard=application
        ).service
        copied = CoreHandler().duplicate_application(member, application)
        copied_integration_id = DashboardDataSource.objects.get(
            dashboard=copied
        ).service.integration_id
    else:
        workflow = _workflow_using(data_fixture, workspace, integration)
        node = next(
            node
            for node in AutomationNodeHandler().get_nodes(workflow=workflow)
            if node.get_type().type == "local_baserow_list_rows"
        )
        original_service = node.service
        if copy_kind == "automation":
            copied = CoreHandler().duplicate_application(member, workflow.automation)
            copied_workflow = copied.workflows.get()
        elif copy_kind == "workflow":
            copied_workflow = AutomationWorkflowService().duplicate_workflow(
                member, workflow
            )
        else:
            copied_node = AutomationNodeService().duplicate_node(member, node.id)
        if copy_kind != "node":
            copied_node = next(
                node
                for node in AutomationNodeHandler().get_nodes(workflow=copied_workflow)
                if node.get_type().type == "local_baserow_list_rows"
            )
        copied_integration_id = copied_node.service.integration_id

    assert copied_integration_id == (integration.id if allowed else None)
    original_service.refresh_from_db()
    assert original_service.integration_id == integration.id


@pytest.mark.django_db
@pytest.mark.parametrize("allowed", [False, True])
@pytest.mark.parametrize("explicit_actor", [False, True])
def test_snapshot_storage_preserves_references_but_restore_checks_current_policy(
    data_fixture, allowed, explicit_actor
):
    """Snapshots preserve configuration; restoring checks the restoring actor."""
    from baserow.core.integrations.usage_permissions import (
        IntegrationUsagePermissionsHandler,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    integration = _workspace_integration(data_fixture, workspace, admin)
    builder = _builder_using(data_fixture, workspace, integration)
    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=builder, name="snap", created_by=admin
    )
    IntegrationUsagePermissionsHandler.set(
        integration, [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    SnapshotHandler().perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()
    assert (
        _data_source_integration_id(snapshot.snapshot_to_application_id)
        == integration.id
    )

    actor = member if explicit_actor else admin
    excluded = admin if explicit_actor else member
    IntegrationUsagePermissionsHandler.set(
        integration,
        [
            {
                "subject_type": "auth.User",
                "subject_id": actor.id if allowed else excluded.id,
            }
        ],
    )
    restored = SnapshotHandler().perform_restore(
        snapshot, Progress(total=100), restored_by=member if explicit_actor else None
    )

    assert _data_source_integration_id(restored.id) == (
        integration.id if allowed or not explicit_actor else None
    )
    assert _data_source_integration_id(builder.id) == integration.id


@pytest.mark.django_db
@pytest.mark.parametrize("allowed", [False, True])
@pytest.mark.parametrize("local", [False, True])
def test_duplicating_an_element_checks_integration_policy(data_fixture, allowed, local):
    """Element action imports enforce delegation even with an explicit ID mapping."""
    from baserow.contrib.builder.elements.service import ElementService
    from baserow.core.integrations.usage_permissions import (
        IntegrationUsagePermissionsHandler,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    integration = _workspace_integration(data_fixture, workspace, admin)
    builder = data_fixture.create_builder_application(workspace=workspace)
    if local:
        integration = data_fixture.create_local_baserow_integration(
            application=builder,
            user=admin,
            edit_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
        )
    page = data_fixture.create_builder_page(builder=builder)
    button = data_fixture.create_builder_button_element(page=page)
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration
    )
    data_fixture.create_local_baserow_create_row_workflow_action(
        element=button, service=service, event="click"
    )
    IntegrationUsagePermissionsHandler.set(
        integration,
        [
            {
                "subject_type": "auth.User",
                "subject_id": member.id if allowed else admin.id,
            }
        ],
    )

    copied = ElementService().duplicate_element(member, button)

    assert copied["workflow_actions"][0].service.integration_id == (
        integration.id if allowed else None
    )
    service.refresh_from_db()
    assert service.integration_id == integration.id


@pytest.mark.django_db
@pytest.mark.parametrize("snapshot_copy", [False, True])
def test_internal_application_copies_keep_local_permissions(
    data_fixture, snapshot_copy
):
    """Local ACLs survive a duplicate and a round trip through snapshot storage."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    app = data_fixture.create_builder_application(workspace=workspace)
    policy = [{"subject_type": "auth.User", "subject_id": admin.id}]
    data_fixture.create_smtp_integration(
        application=app, usage_permissions=policy, edit_permissions=policy
    )
    if snapshot_copy:
        snapshot = data_fixture.create_snapshot(
            snapshot_from_application=app, name="snap", created_by=admin
        )
        SnapshotHandler().perform_create(snapshot, Progress(total=100))
        snapshot.refresh_from_db()
        copy = SnapshotHandler().perform_restore(
            snapshot, Progress(total=100), restored_by=admin
        )
    else:
        copy = CoreHandler().duplicate_application(admin, app)
    item = copy.integrations.get()
    assert item.usage_permissions == policy
    assert item.edit_permissions == policy


@pytest.mark.django_db
@pytest.mark.parametrize("copy_kind", ["page", "element", "workflow", "node"])
@pytest.mark.parametrize("as_admin", [False, True])
def test_same_application_copy_checks_own_integration_identity_policy(
    data_fixture, copy_kind, as_admin
):
    """Copied consumers require identity delegation; existing consumers retain it."""
    from baserow.contrib.automation.nodes.service import AutomationNodeService
    from baserow.contrib.automation.workflows.service import AutomationWorkflowService
    from baserow.contrib.builder.elements.service import ElementService
    from baserow.contrib.builder.pages.service import PageService
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    delegate = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member, delegate])
    actor = admin if as_admin else member
    application = (
        data_fixture.create_builder_application(workspace=workspace)
        if copy_kind in {"page", "element"}
        else data_fixture.create_automation_application(workspace=workspace)
    )
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(
        identity, [{"subject_type": "auth.User", "subject_id": delegate.id}]
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )
    if copy_kind in {"page", "element"}:
        page = data_fixture.create_builder_page(builder=application)
        if copy_kind == "page":
            original = data_fixture.create_builder_local_baserow_list_rows_data_source(
                page=page, integration=integration
            ).service
            copied_page = PageService().duplicate_page(actor, page)
            copied = DataSource.objects.get(page=copied_page).service
        else:
            button = data_fixture.create_builder_button_element(page=page)
            original = data_fixture.create_local_baserow_upsert_row_service(
                integration=integration
            )
            data_fixture.create_local_baserow_create_row_workflow_action(
                element=button, service=original, event="click"
            )
            copied = (
                ElementService()
                .duplicate_element(actor, button)["workflow_actions"][0]
                .service
            )
    else:
        workflow = data_fixture.create_automation_workflow(automation=application)
        node = data_fixture.create_automation_node(
            workflow=workflow,
            type="local_baserow_list_rows",
            reference_node_id=workflow.get_trigger().id,
            service_kwargs={"integration": integration},
        )
        original = node.service
        if copy_kind == "node":
            copied = AutomationNodeService().duplicate_node(actor, node.id).service
        else:
            copied_workflow = AutomationWorkflowService().duplicate_workflow(
                actor, workflow
            )
            copied = next(
                node.service
                for node in AutomationNodeHandler().get_nodes(workflow=copied_workflow)
                if node.get_type().type == "local_baserow_list_rows"
            )
    assert copied.integration_id == (integration.id if as_admin else None)
    original.refresh_from_db()
    assert original.integration_id == integration.id


@pytest.mark.django_db
def test_retained_mapping_filters_only_scoped_own_references_and_preserves_remaps(
    data_fixture, mocker
):
    """Own scope is explicit; mapped copies and actorless snapshots retain semantics."""
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )
    from baserow.core.integrations.handler import IntegrationHandler
    from baserow.core.utils import MirrorDict

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    owner = data_fixture.create_builder_application(workspace=workspace)
    other = data_fixture.create_builder_application(workspace=workspace)
    shared = data_fixture.create_shared_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(
        identity, [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    own, mapped, unrelated, workspace_integration = [
        data_fixture.create_local_baserow_integration(
            application=application, authorized_identity=identity
        )
        for application in (owner, owner, other, shared)
    ]
    mapping = MirrorDict()
    mapping[mapped.id] = 99999999
    from baserow.core.usage_permissions.permission_manager import (
        UsagePermissionsPermissionManagerType,
    )

    evaluate = mocker.spy(
        UsagePermissionsPermissionManagerType, "check_multiple_permissions"
    )
    IntegrationHandler().prepare_integration_id_mapping(
        {"integrations": mapping},
        workspace.id,
        ImportExportConfig(
            include_permission_data=True, is_duplicate=True, copied_by=member
        ),
        application_id=owner.id,
    )
    assert mapping[own.id] is None
    assert mapping[workspace_integration.id] is None
    assert mapping[mapped.id] == 99999999
    assert mapping[unrelated.id] == unrelated.id
    assert {
        check.context.id
        for call in evaluate.call_args_list
        for check in call.args[1]
        if check.operation_name == "application.integration.associate"
    } == {
        own.id,
        workspace_integration.id,
    }
    snapshot_mapping = MirrorDict()
    IntegrationHandler().prepare_integration_id_mapping(
        {"integrations": snapshot_mapping},
        workspace.id,
        ImportExportConfig(include_permission_data=True, is_duplicate=True),
        application_id=owner.id,
    )
    assert dict(snapshot_mapping) == {}
    assert snapshot_mapping[own.id] == own.id


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_own_reference_filter_batches_distinct_identity_checks(
    data_fixture, django_assert_num_queries, count
):
    """Filtering copied own references loads policies and memberships in bulk."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )
    from baserow.core.integrations.handler import IntegrationHandler
    from baserow.core.utils import MirrorDict

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    integrations = []
    for _ in range(count):
        identity = data_fixture.create_identity(workspace=workspace)
        IdentityUsagePermissionsHandler.set(
            identity, [{"subject_type": "auth.User", "subject_id": admin.id}]
        )
        integrations.append(
            data_fixture.create_local_baserow_integration(
                application=application, authorized_identity=identity
            )
        )
    mapping = MirrorDict()
    with local_cache.context(), django_assert_num_queries(10):
        IntegrationHandler().prepare_integration_id_mapping(
            {"integrations": mapping},
            workspace.id,
            ImportExportConfig(
                include_permission_data=True, is_duplicate=True, copied_by=member
            ),
            application_id=application.id,
        )
    assert all(mapping[integration.id] is None for integration in integrations)
