from decimal import Decimal

import pytest

from baserow.contrib.integrations.local_baserow.models import LocalBaserowIntegration
from baserow.core.exceptions import (
    ApplicationOperationNotSupported,
    CannotCalculateIntermediateOrder,
)
from baserow.core.integrations.exceptions import (
    IntegrationDoesNotExist,
    IntegrationNotInApplication,
    IntegrationNotInWorkspace,
    IntegrationTypeNotAllowed,
)
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.models import Integration
from baserow.core.integrations.registries import (
    IntegrationType,
    integration_type_registry,
)
from baserow.core.registries import ImportExportConfig, application_type_registry
from baserow.core.trash.handler import TrashHandler
from baserow.core.utils import MirrorDict

DUPLICATE = ImportExportConfig(include_permission_data=False, is_duplicate=True)


def pytest_generate_tests(metafunc):
    if "integration_type" in metafunc.fixturenames:
        metafunc.parametrize(
            "integration_type",
            [
                pytest.param(e, id=e.type)
                for e in integration_type_registry.get_all()
                # The tests create them on an application builder.
                if e.supports_application_type(application_type_registry.get("builder"))
            ],
        )


@pytest.mark.django_db
def test_create_integration(data_fixture, integration_type: IntegrationType):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration = IntegrationHandler().create_integration(
        integration_type,
        application=application,
        **integration_type.prepare_values({}, user),
    )

    assert integration.application.id == application.id

    assert integration.order == 1
    assert Integration.objects.count() == 1


@pytest.mark.django_db
def test_create_integration_bad_application(data_fixture, monkeypatch):
    # Every registered application type supports integrations now, so the
    # guard is exercised by turning one off. The type has to be one the
    # application would otherwise accept, or the allow-list refuses it either
    # way and the flag is never read.
    user = data_fixture.create_user()
    application = data_fixture.create_database_application(user=user)
    application_type = application_type_registry.get("database")
    monkeypatch.setattr(application_type, "supports_integrations", False)

    integration_type = integration_type_registry.get("slack_bot")

    with pytest.raises(ApplicationOperationNotSupported):
        IntegrationHandler().create_integration(
            integration_type,
            application=application,
            **integration_type.prepare_values({}, user),
        )


@pytest.mark.django_db
def test_get_integration(data_fixture):
    integration = data_fixture.create_local_baserow_integration()
    assert IntegrationHandler().get_integration(integration.id).id == integration.id


@pytest.mark.django_db
def test_get_integration_does_not_exist(data_fixture):
    with pytest.raises(IntegrationDoesNotExist):
        assert IntegrationHandler().get_integration(0)


@pytest.mark.django_db
def test_get_integrations(data_fixture):
    builder = data_fixture.create_builder_application()
    integration1 = data_fixture.create_local_baserow_integration(application=builder)
    integration2 = data_fixture.create_local_baserow_integration(application=builder)
    integration3 = data_fixture.create_local_baserow_integration(application=builder)

    integrations = IntegrationHandler().get_integrations(application=builder)

    assert [e.id for e in integrations] == [
        integration1.id,
        integration2.id,
        integration3.id,
    ]

    assert isinstance(integrations[0], LocalBaserowIntegration)


@pytest.mark.django_db
def test_get_usable_integrations(data_fixture):
    workspace = data_fixture.create_workspace()
    builder = data_fixture.create_builder_application(workspace=workspace)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    own = data_fixture.create_local_baserow_integration(application=builder)
    workspace_integration = data_fixture.create_smtp_integration(
        application=shared_application
    )
    # Neither another application's integration in the workspace nor the
    # workspace integration of another workspace can be used.
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_builder_application(workspace=workspace)
    )
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application()
    )

    integrations = IntegrationHandler().get_usable_integrations(builder)

    assert sorted(i.id for i in integrations) == sorted(
        [own.id, workspace_integration.id]
    )
    assert {type(i) for i in integrations} == {
        LocalBaserowIntegration,
        type(workspace_integration),
    }


@pytest.mark.django_db
def test_get_usable_integrations_of_a_published_copy(data_fixture):
    workspace = data_fixture.create_workspace()
    data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    published_builder = data_fixture.create_builder_application(workspace=None)
    own = data_fixture.create_local_baserow_integration(application=published_builder)

    integrations = IntegrationHandler().get_usable_integrations(published_builder)

    assert [i.id for i in integrations] == [own.id]


@pytest.mark.django_db
def test_delete_integration(data_fixture):
    integration = data_fixture.create_local_baserow_integration()

    IntegrationHandler().delete_integration(integration)

    assert Integration.objects.count() == 0


@pytest.mark.django_db
def test_update_integration(data_fixture):
    user = data_fixture.create_user()
    user2 = data_fixture.create_user()
    integration = data_fixture.create_local_baserow_integration(user=user)

    integration_type = integration_type_registry.get("local_baserow")

    integration_updated = IntegrationHandler().update_integration(
        integration_type,
        integration,
        authorized_subject_type="auth.User",
        authorized_subject_id=user2.id,
    )

    assert integration_updated.authorized_subject == user2


@pytest.mark.django_db
def test_update_integration_invalid_values(data_fixture):
    integration = data_fixture.create_local_baserow_integration()

    integration_type = integration_type_registry.get("local_baserow")

    integration_updated = IntegrationHandler().update_integration(
        integration_type, integration, nonsense="hello"
    )

    assert not hasattr(integration_updated, "nonsense")


@pytest.mark.django_db
def test_move_integration_end_of_application(data_fixture):
    builder = data_fixture.create_builder_application()
    integration1 = data_fixture.create_local_baserow_integration(application=builder)
    integration2 = data_fixture.create_local_baserow_integration(application=builder)
    integration3 = data_fixture.create_local_baserow_integration(application=builder)

    integration_moved = IntegrationHandler().move_integration(integration1)

    assert (
        Integration.objects.filter(application=builder).last().id
        == integration_moved.id
    )


@pytest.mark.django_db
def test_move_integration_before(data_fixture):
    builder = data_fixture.create_builder_application()
    integration1 = data_fixture.create_local_baserow_integration(application=builder)
    integration2 = data_fixture.create_local_baserow_integration(application=builder)
    integration3 = data_fixture.create_local_baserow_integration(application=builder)

    IntegrationHandler().move_integration(integration3, before=integration2)

    assert [e.id for e in Integration.objects.filter(application=builder).all()] == [
        integration1.id,
        integration3.id,
        integration2.id,
    ]


@pytest.mark.django_db
def test_move_integration_before_fails(data_fixture):
    builder = data_fixture.create_builder_application()
    integration1 = data_fixture.create_local_baserow_integration(
        application=builder, order="2.99999999999999999998"
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=builder, order="2.99999999999999999999"
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=builder, order="3.0000"
    )

    with pytest.raises(CannotCalculateIntermediateOrder):
        IntegrationHandler().move_integration(integration3, before=integration2)


@pytest.mark.django_db
def test_recalculate_full_orders(data_fixture):
    builder = data_fixture.create_builder_application()
    integration1 = data_fixture.create_local_baserow_integration(
        application=builder, order="1.99999999999999999999"
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=builder, order="2.00000000000000000000"
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=builder, order="1.99999999999999999999"
    )
    integration4 = data_fixture.create_local_baserow_integration(
        application=builder, order="2.10000000000000000000"
    )
    integration5 = data_fixture.create_local_baserow_integration(
        application=builder, order="3.00000000000000000000"
    )
    integration6 = data_fixture.create_local_baserow_integration(
        application=builder, order="1.00000000000000000001"
    )
    integration7 = data_fixture.create_local_baserow_integration(
        application=builder, order="3.99999999999999999999"
    )
    integration8 = data_fixture.create_local_baserow_integration(
        application=builder, order="4.00000000000000000001"
    )

    builder2 = data_fixture.create_builder_application()

    integrationA = data_fixture.create_local_baserow_integration(
        application=builder2, order="1.99999999999999999999"
    )
    integrationB = data_fixture.create_local_baserow_integration(
        application=builder2, order="2.00300000000000000000"
    )

    IntegrationHandler().recalculate_full_orders(builder)

    integrations = Integration.objects.filter(application=builder)
    assert integrations[0].id == integration6.id
    assert integrations[0].order == Decimal("1.00000000000000000000")

    assert integrations[1].id == integration1.id
    assert integrations[1].order == Decimal("2.00000000000000000000")

    assert integrations[2].id == integration3.id
    assert integrations[2].order == Decimal("3.00000000000000000000")

    assert integrations[3].id == integration2.id
    assert integrations[3].order == Decimal("4.00000000000000000000")

    assert integrations[4].id == integration4.id
    assert integrations[4].order == Decimal("5.00000000000000000000")

    assert integrations[5].id == integration5.id
    assert integrations[5].order == Decimal("6.00000000000000000000")

    assert integrations[6].id == integration7.id
    assert integrations[6].order == Decimal("7.00000000000000000000")

    assert integrations[7].id == integration8.id
    assert integrations[7].order == Decimal("8.00000000000000000000")

    # Other page integrations shouldn't be reordered
    integrations = Integration.objects.filter(application=builder2)
    assert integrations[0].id == integrationA.id
    assert integrations[0].order == Decimal("1.99999999999999999999")

    assert integrations[1].id == integrationB.id
    assert integrations[1].order == Decimal("2.00300000000000000000")


@pytest.mark.django_db
def test_check_integration_usable(data_fixture):
    integration = data_fixture.create_local_baserow_integration()
    application = integration.application
    other_application = data_fixture.create_builder_application(
        workspace=application.workspace
    )
    other_workspace = data_fixture.create_workspace()
    handler = IntegrationHandler()

    # Only the given constraints are checked.
    handler.check_integration_usable(integration)
    handler.check_integration_usable(
        integration,
        application_id=application.id,
        workspace_id=application.workspace_id,
        integration_types=["local_baserow"],
    )

    with pytest.raises(IntegrationNotInApplication):
        handler.check_integration_usable(
            integration, application_id=other_application.id
        )
    with pytest.raises(IntegrationNotInWorkspace):
        handler.check_integration_usable(integration, workspace_id=other_workspace.id)
    with pytest.raises(IntegrationTypeNotAllowed):
        handler.check_integration_usable(integration, integration_types=["smtp"])

    assert handler.is_integration_usable(integration, application_id=application.id)
    assert not handler.is_integration_usable(
        integration, application_id=other_application.id
    )


@pytest.mark.django_db
def test_check_integration_usable_accepts_the_workspace_integrations(data_fixture):
    workspace = data_fixture.create_workspace()
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    automation = data_fixture.create_automation_application(workspace=workspace)
    handler = IntegrationHandler()

    for application in [builder, automation, shared_application]:
        handler.check_integration_usable(
            integration,
            application_id=application.id,
            workspace_id=workspace.id,
            integration_types=["local_baserow"],
        )

    # An application's own integration stays out of reach of its siblings.
    own_integration = data_fixture.create_local_baserow_integration(application=builder)
    with pytest.raises(IntegrationNotInApplication):
        handler.check_integration_usable(own_integration, application_id=automation.id)


@pytest.mark.django_db
def test_check_integration_usable_refuses_the_integrations_of_another_workspace(
    data_fixture,
):
    shared_application = data_fixture.create_shared_application()
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application
    )
    other_builder = data_fixture.create_builder_application(
        workspace=data_fixture.create_workspace()
    )

    with pytest.raises(IntegrationNotInApplication):
        IntegrationHandler().check_integration_usable(
            integration, application_id=other_builder.id
        )


@pytest.mark.django_db
def test_check_integration_usable_refuses_the_workspace_integrations_when_published(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    published_builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=builder, published_to=published_builder
    )

    # Publishing copies the workspace integrations, so a published copy never
    # reads through the originals.
    with pytest.raises(IntegrationNotInApplication):
        IntegrationHandler().check_integration_usable(
            integration, application_id=published_builder.id
        )


@pytest.mark.django_db
def test_check_integration_usable_caches_the_workspace_integration_answer(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    own_integration = data_fixture.create_local_baserow_integration(application=builder)
    handler = IntegrationHandler()

    # An application's own integration needs no query.
    with django_assert_num_queries(0):
        handler.check_integration_usable(own_integration, application_id=builder.id)

    with django_assert_num_queries(1):
        handler.check_integration_usable(integration, application_id=builder.id)
        handler.check_integration_usable(integration, application_id=builder.id)


@pytest.mark.django_db
def test_get_integration_including_trashed(data_fixture):
    user = data_fixture.create_user()
    integration = data_fixture.create_local_baserow_integration(user=user)
    application = integration.application
    TrashHandler.trash(user, application.workspace, application, integration)

    with pytest.raises(IntegrationDoesNotExist):
        IntegrationHandler().get_integration(integration.id)
    assert (
        IntegrationHandler().get_integration_including_trashed(integration.id).id
        == integration.id
    )
    with pytest.raises(IntegrationDoesNotExist):
        IntegrationHandler().get_integration_including_trashed(0)


@pytest.mark.django_db
def test_get_integration_for_import(data_fixture):
    user = data_fixture.create_user()
    integration = data_fixture.create_local_baserow_integration(user=user)
    application = integration.application
    imported = data_fixture.create_local_baserow_integration(application=application)
    other_application = data_fixture.create_builder_application(user=user)
    handler = IntegrationHandler()
    id_mapping = {"integrations": {integration.id: imported.id}}

    assert handler.get_integration_for_import(None, id_mapping) is None
    assert handler.get_integration_for_import(0, id_mapping) is None
    # A mapped ID resolves to the imported integration.
    assert (
        handler.get_integration_for_import(
            integration.id, id_mapping, application_id=application.id
        ).id
        == imported.id
    )
    # A duplicate keeps an unmapped ID when it belongs to the target application,
    # trashed or not.
    TrashHandler.trash(user, application.workspace, application, imported)
    assert (
        handler.get_integration_for_import(
            imported.id,
            {"integrations": MirrorDict()},
            application_id=application.id,
        ).id
        == imported.id
    )
    # An explicit mapping without this reference drops it.
    assert (
        handler.get_integration_for_import(
            imported.id, {"integrations": {}}, application_id=application.id
        )
        is None
    )
    # It's dropped when it belongs to another application.
    assert (
        handler.get_integration_for_import(
            imported.id,
            {"integrations": MirrorDict()},
            application_id=other_application.id,
        )
        is None
    )


@pytest.mark.django_db
def test_get_integration_for_import_keeps_a_workspace_integration_of_the_target(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared_application
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    other_builder = data_fixture.create_builder_application(
        workspace=data_fixture.create_workspace()
    )
    published_builder = data_fixture.create_builder_application(workspace=None)
    handler = IntegrationHandler()
    id_mapping = {}
    IntegrationHandler().prepare_integration_id_mapping(
        id_mapping, workspace.id, DUPLICATE
    )

    assert (
        handler.get_integration_for_import(
            integration.id,
            id_mapping,
            application_id=builder.id,
        ).id
        == integration.id
    )
    for application in [other_builder, published_builder]:
        assert (
            handler.get_integration_for_import(
                integration.id,
                id_mapping,
                application_id=application.id,
            )
            is None
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "import_export_config,kept",
    [
        pytest.param(DUPLICATE, True, id="duplicate"),
        pytest.param(
            ImportExportConfig(
                include_permission_data=False, is_duplicate=True, is_template=True
            ),
            False,
            id="template",
        ),
        pytest.param(
            ImportExportConfig(include_permission_data=False, is_publishing=True),
            False,
            id="publishing",
        ),
        pytest.param(
            ImportExportConfig(include_permission_data=False), False, id="file"
        ),
    ],
)
def test_prepared_mapping_keeps_workspace_integrations_only_in_duplicates(
    data_fixture, import_export_config, kept
):
    workspace = data_fixture.create_workspace()
    integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    builder = data_fixture.create_builder_application(workspace=workspace)

    id_mapping = {}
    IntegrationHandler().prepare_integration_id_mapping(
        id_mapping, workspace.id, import_export_config
    )
    imported = IntegrationHandler().get_integration_for_import(
        integration.id,
        id_mapping,
        application_id=builder.id,
    )

    assert (imported is not None) is kept


@pytest.mark.django_db
def test_check_integration_usable_accepts_the_workspace_integrations_in_a_snapshot(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    snapshot = data_fixture.create_snapshot(
        user=user,
        snapshot_from_application=builder,
        snapshot_to_application=data_fixture.create_builder_application(workspace=None),
    )
    other_snapshot = data_fixture.create_snapshot(
        user=user,
        snapshot_from_application=data_fixture.create_builder_application(
            workspace=data_fixture.create_workspace(user=user)
        ),
        snapshot_to_application=data_fixture.create_builder_application(workspace=None),
    )
    handler = IntegrationHandler()

    # A snapshot keeps the workspace integrations of the application it's taken
    # from, so its restore uses them again.
    assert handler.is_integration_usable(
        integration, application_id=snapshot.snapshot_to_application_id
    )
    assert not handler.is_integration_usable(
        integration, application_id=other_snapshot.snapshot_to_application_id
    )


@pytest.mark.django_db
def test_export_referenced_workspace_integrations(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    builder = data_fixture.create_builder_application(workspace=workspace)
    used = data_fixture.create_local_baserow_integration(
        application=shared_application, name="Used"
    )
    data_fixture.create_local_baserow_integration(
        application=shared_application, name="Unused"
    )
    trashed = data_fixture.create_local_baserow_integration(
        application=shared_application, name="Trashed"
    )
    TrashHandler.trash(user, workspace, None, trashed)
    own = data_fixture.create_local_baserow_integration(application=builder)
    other_workspace_integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application()
    )
    integration_ids = [
        used.id,
        used.id,
        trashed.id,
        own.id,
        other_workspace_integration.id,
    ]
    handler = IntegrationHandler()

    exported = handler.export_referenced_workspace_integrations(
        builder,
        integration_ids,
        ImportExportConfig(include_permission_data=False),
    )

    # Only the live workspace integrations of this workspace, once each.
    assert [integration["id"] for integration in exported] == [used.id]
    assert exported[0]["name"] == "Used"
    assert exported[0]["type"] == "local_baserow"

    # A duplicate keeps referring to them.
    assert (
        handler.export_referenced_workspace_integrations(
            builder, integration_ids, DUPLICATE
        )
        == []
    )


@pytest.mark.django_db
def test_get_integration_workspace_id_of_published_copies(data_fixture):
    workspace = data_fixture.create_workspace()
    handler = IntegrationHandler()

    builder = data_fixture.create_builder_application(workspace=workspace)
    published_builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=builder, published_to=published_builder
    )
    workflow = data_fixture.create_automation_workflow(
        automation=data_fixture.create_automation_application(workspace=workspace)
    )
    published_automation = data_fixture.create_automation_application(
        workspace=None, published_from=workflow
    )
    unpublished_copy = data_fixture.create_builder_application(workspace=None)

    for application in [builder, published_builder, published_automation]:
        integration = data_fixture.create_local_baserow_integration(
            application=application
        )
        assert handler.get_integration_workspace_id(integration) == workspace.id
        assert handler.is_integration_usable(integration, workspace_id=workspace.id)

    # A copy that can't be traced back to a workspace fits none.
    integration = data_fixture.create_local_baserow_integration(
        application=unpublished_copy
    )
    assert handler.get_integration_workspace_id(integration) is None
    assert not handler.is_integration_usable(integration, workspace_id=workspace.id)


@pytest.mark.django_db
def test_prepared_integration_mapping_retains_only_shared_references_in_workspace(
    data_fixture,
):
    """Internal copies seed shared IDs, including trash, without borrowing other apps' credentials."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    shared = data_fixture.create_shared_application(workspace=workspace)
    available = data_fixture.create_smtp_integration(application=shared)
    trashed = data_fixture.create_smtp_integration(application=shared)
    TrashHandler.trash(user, workspace, shared, trashed)
    own = data_fixture.create_smtp_integration(
        application=data_fixture.create_builder_application(workspace=workspace)
    )
    foreign = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(user=user)
    )
    id_mapping = {}

    IntegrationHandler().prepare_integration_id_mapping(
        id_mapping, workspace.id, DUPLICATE
    )

    assert id_mapping["integrations"] == {
        available.id: available.id,
        trashed.id: trashed.id,
    }
    assert own.id not in id_mapping["integrations"]
    assert foreign.id not in id_mapping["integrations"]


def test_preparation_preserves_explicit_and_mirrored_integration_mappings():
    """An import's explicit policy is not replaced by default workspace mappings."""
    for integrations in [{}, {7: 12}, MirrorDict()]:
        id_mapping = {"integrations": integrations}
        IntegrationHandler().prepare_integration_id_mapping(id_mapping, 1, DUPLICATE)
        assert id_mapping["integrations"] is integrations
    assert integrations.get(7) == 7


@pytest.mark.django_db
@pytest.mark.parametrize("mapping_kind", ["new", "identity", "mirror", "remapped"])
@pytest.mark.parametrize("allowed", [False, True])
def test_prepare_mapping_filters_shared_references_but_preserves_copies(
    data_fixture, mapping_kind, allowed
):
    """Delegation filters retained IDs without overwriting an imported copy's ID."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    shared = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_shared_application(workspace=workspace),
        user=admin,
        usage_permissions=[
            {
                "subject_type": "auth.User",
                "subject_id": member.id if allowed else admin.id,
            }
        ],
    )
    copy = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_builder_application(workspace=workspace),
        user=member,
    )
    mapping = {}
    if mapping_kind == "mirror":
        mapping["integrations"] = MirrorDict()
    elif mapping_kind != "new":
        mapping["integrations"] = {
            shared.id: copy.id if mapping_kind == "remapped" else shared.id
        }

    IntegrationHandler().prepare_integration_id_mapping(
        mapping,
        workspace.id,
        ImportExportConfig(
            include_permission_data=True, is_duplicate=True, copied_by=member
        ),
    )

    expected = copy.id if mapping_kind == "remapped" else shared.id if allowed else None
    assert mapping["integrations"].get(shared.id) == expected
