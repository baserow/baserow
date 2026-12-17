from django.urls import reverse

import pytest
from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowListRowsUserServiceType,
)
from baserow.core.exceptions import PermissionException
from baserow.core.identities.service import IdentityService
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.test_utils.pytest_conftest import FakeDispatchContext


def association_allowed(instance, user):
    """Check the registered association operation with the current membership."""
    from baserow.core.handler import CoreHandler
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )
    from baserow.core.integrations.models import Integration

    if isinstance(instance, Integration):
        workspace = instance.application.workspace
        context = instance
        operation = "application.integration.associate"
    else:
        context = IdentityUsagePermissionsHandler.get_memberships([instance.id])[
            instance.id
        ][0]
        workspace = context.workspace
        operation = "identity.associate"
    if workspace is None:
        return True
    return CoreHandler().check_permissions(
        user,
        operation,
        workspace=workspace,
        context=context,
        raise_permission_exceptions=False,
    )


def person(user):
    return {"subject_type": "auth.User", "subject_id": user.id}


@pytest.mark.django_db
def test_identity_usage_selection_and_binding_require_the_same_grant(data_fixture):
    """A hidden choice cannot be bound by submitting its ID directly."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    service = IdentityService()
    open_identity = service.create_identity(admin, workspace, name="Everyone")
    restricted = service.create_identity(
        admin, workspace, name="Selected", usage_permissions=[person(admin)]
    )
    assert set(service.list_identities(member, workspace, for_selection=True)) == {
        open_identity
    }
    integration_service = IntegrationService()
    integration_type = integration_type_registry.get("local_baserow")
    with pytest.raises(PermissionException):
        integration_service.create_integration(
            member,
            integration_type,
            application,
            authorized_subject_type="auth.User",
            authorized_subject_id=restricted.id,
        )
    service.update_identity(admin, restricted, usage_permissions=[person(member)])
    integration = integration_service.create_integration(
        member,
        integration_type,
        application,
        authorized_subject_type="auth.User",
        authorized_subject_id=restricted.id,
    )
    assert integration.authorized_subject == restricted
    assert set(service.list_identities(member, workspace, for_selection=True)) == {
        open_identity,
        restricted,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "identity_allows,integration_allows",
    [(True, False), (False, True), (False, False), (True, True)],
)
def test_workspace_integration_intersects_both_policies(
    data_fixture, identity_allows, integration_allows
):
    """Both policies must allow selection, defaults and direct ID submissions."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(
        identity, [person(member)] if identity_allows else [person(admin)]
    )
    shared = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared,
        authorized_identity=identity,
        usage_permissions=[person(member)] if integration_allows else [person(admin)],
    )
    service = IntegrationService()
    allowed = identity_allows and integration_allows
    from baserow.api.integrations.serializers import (
        WorkspaceIntegrationsSerializer,
    )

    integrations = service.get_workspace_integrations(member, application)[2]
    assert [item.id for item in integrations] == [integration.id]
    payload = WorkspaceIntegrationsSerializer(
        {
            "shared_application": shared,
            "integration_types": ["local_baserow"],
            "integrations": integrations,
        },
        context={"user": member},
    ).data
    assert payload["integrations"][0]["can_associate"] is allowed
    assert "association_allowed_ids" not in payload
    assert payload["integrations"][0]["id"] == integration.id
    assert service.get_default_integration(member, application, "local_baserow") == (
        integration if allowed else None
    )
    if allowed:
        service.check_can_use_integration(member, integration, application)
    else:
        with pytest.raises(PermissionException):
            service.check_can_use_integration(member, integration, application)
        with pytest.raises(PermissionException):
            LocalBaserowListRowsUserServiceType().prepare_values(
                {"integration_id": integration.id}, member
            )
    # Workspace admins retain full access regardless of the policy.
    assert [i.id for i in service.get_integrations(admin, shared)] == [integration.id]


@pytest.mark.django_db
def test_restricting_an_identity_preserves_existing_integration_associations(
    data_fixture,
):
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=data_fixture.create_builder_application(workspace=workspace),
        authorized_identity=identity,
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        integration=integration
    )
    IdentityService().update_identity(
        admin, identity, usage_permissions=[person(admin)]
    )
    service_type = LocalBaserowListRowsUserServiceType()
    assert service_type.prepare_values({}, member, instance=service) == {}
    assert (
        service_type.prepare_values(
            {"integration_id": integration.id}, member, instance=service
        )["integration"]
        == integration
    )
    assert list(
        IntegrationService().get_integrations(member, integration.application)
    ) == [integration]
    with pytest.raises(PermissionException):
        service_type.prepare_values({"integration_id": integration.id}, member)
    other = data_fixture.create_local_baserow_integration(
        application=integration.application, authorized_identity=identity
    )
    with pytest.raises(PermissionException):
        service_type.prepare_values(
            {"integration_id": other.id}, member, instance=service
        )
    assert (
        service_type.prepare_values({"integration_id": None}, member, instance=service)[
            "integration"
        ]
        is None
    )


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_only_admins_can_change_usage_permissions(api_client, data_fixture, resource):
    """A member cannot clear an identity or shared integration policy."""
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    if resource == "identity":
        instance = data_fixture.create_identity(workspace=workspace)
        url = reverse("api:identities:item", kwargs={"identity_id": instance.id})
    else:
        instance = data_fixture.create_smtp_integration(
            application=data_fixture.create_shared_application(workspace=workspace)
        )
        url = reverse("api:integrations:item", kwargs={"integration_id": instance.id})
    response = api_client.patch(
        url, {"usage_permissions": []}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == 401
    instance.refresh_from_db()
    assert (
        IdentityUsagePermissionsHandler.get(instance)
        if resource == "identity"
        else instance.usage_permissions
    ) is None


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_admin_api_stores_and_clears_usage_permissions(
    api_client, data_fixture, resource
):
    """An admin can restrict the resource and then reopen access."""
    admin, token = data_fixture.create_user_and_token()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    if resource == "identity":
        instance = data_fixture.create_identity(workspace=workspace)
        url = reverse("api:identities:item", kwargs={"identity_id": instance.id})
    else:
        instance = data_fixture.create_smtp_integration(
            application=data_fixture.create_shared_application(workspace=workspace)
        )
        url = reverse("api:integrations:item", kwargs={"integration_id": instance.id})
    from baserow.core.identities.models import IdentityUsagePermissions
    from baserow.core.integrations.models import IntegrationUsagePermissions

    policy_model = (
        IdentityUsagePermissions
        if resource == "identity"
        else IntegrationUsagePermissions
    )
    owner = (
        {"identity": instance} if resource == "identity" else {"integration": instance}
    )
    assert not policy_model.objects.filter(**owner).exists()
    # Previously stored empty policies also resolve to the Everyone default.
    policy_model.objects.create(**owner, subjects=[])
    instance.refresh_from_db()
    assert policy_model.objects.get_for(instance) is None
    assert association_allowed(instance, member)
    response = api_client.patch(
        url,
        {"name": "Renamed resource"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200
    assert response.json()["usage_permissions"] is None
    response = api_client.patch(
        url,
        {"usage_permissions": [person(member)]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["usage_permissions"] == [
        {**person(member), "subject_name": member.first_name}
    ]
    instance.refresh_from_db()
    assert (
        IdentityUsagePermissionsHandler.get(instance)
        if resource == "identity"
        else instance.usage_permissions
    ) == [person(member)]
    assert policy_model.objects.get(**owner).subjects == [person(member)]
    response = api_client.patch(
        url, {"usage_permissions": []}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == 200
    assert response.json()["usage_permissions"] is None
    assert not policy_model.objects.filter(**owner).exists()
    response = api_client.patch(
        url,
        {"usage_permissions": None},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["usage_permissions"] is None

    assert not policy_model.objects.filter(**owner).exists()


@pytest.mark.django_db
def test_policies_reject_foreign_workspace_people_and_identity_accounts(data_fixture):
    admin = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin)
    outsider = data_fixture.create_user()
    identity = data_fixture.create_identity(workspace=workspace)
    for subject in (outsider, identity):
        with pytest.raises(ValidationError):
            IdentityService().update_identity(
                admin, identity, usage_permissions=[person(subject)]
            )
    IdentityUsagePermissionsHandler.set(identity, [person(outsider)])
    assert not association_allowed(identity, outsider)


@pytest.mark.django_db
def test_subject_options_are_admin_only_paginated_and_workspace_scoped(
    api_client, data_fixture
):
    """The unscoped picker lists only workspace members for administrators."""
    admin, token = data_fixture.create_user_and_token(first_name="Admin")
    member, member_token = data_fixture.create_user_and_token(first_name="Member")
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    data_fixture.create_identity(workspace=workspace)
    data_fixture.create_user(first_name="Outside")
    url = reverse(
        "api:workspaces:usage_permissions_subjects",
        kwargs={"workspace_id": workspace.id},
    )
    response = api_client.get(url, {"size": 1}, HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == 200, response.json()
    assert response.json()["count"] == 2
    assert response.json()["results"] == [{**person(admin), "subject_name": "Admin"}]
    response = api_client.get(
        url, {"search": "Member"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.json()["results"] == [{**person(member), "subject_name": "Member"}]
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {member_token}")
    assert response.status_code == 401


@pytest.mark.django_db
def test_usage_policy_does_not_change_published_dispatch(data_fixture):
    """Delegation guards configuration; runtime still uses the integration subject."""
    admin = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin)
    identity = data_fixture.create_identity(workspace=workspace, role_uid="ADMIN")
    IdentityUsagePermissionsHandler.set(identity, [person(admin)])
    database = data_fixture.create_database_application(workspace=workspace)
    table, fields, rows = data_fixture.build_table(
        database=database,
        user=admin,
        columns=[("Name", "text")],
        rows=[["Published data"]],
    )
    from baserow.contrib.builder.data_sources.models import DataSource
    from baserow.contrib.builder.domains.handler import DomainHandler

    builder = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, authorized_identity=identity
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        integration=integration, table=table
    )
    data_fixture.create_builder_data_source(builder=builder, service=service)
    domain = data_fixture.create_builder_custom_domain(builder=builder)
    domain = DomainHandler().publish(domain)
    published_source = DataSource.objects.get(page__builder=domain.published_to)
    result = ServiceHandler().dispatch_service(
        published_source.service.specific, FakeDispatchContext()
    )
    assert result.data["results"][0][fields[0].name] == "Published data"


@pytest.mark.django_db
def test_agent_identity_picker_and_configuration_enforce_usage_permissions(
    data_fixture,
):
    """The Agent's separate run-as selector must enforce the same delegation."""
    from baserow.contrib.agent.service import AgentService

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    agent = data_fixture.create_agent_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityService().update_identity(
        admin, identity, usage_permissions=[person(admin)]
    )
    service = AgentService()
    assert list(service.get_run_as_identities(member, agent.id)) == []
    with pytest.raises(PermissionException):
        service.update_configuration(
            member,
            agent.id,
            run_as_subject_type="auth.User",
            run_as_subject_id=identity.id,
        )
    IdentityService().update_identity(
        admin, identity, usage_permissions=[person(member)]
    )
    assert list(service.get_run_as_identities(member, agent.id)) == [
        {"id": identity.id, "name": identity.first_name}
    ]
    service.update_configuration(
        member, agent.id, run_as_subject_type="auth.User", run_as_subject_id=identity.id
    )
    IdentityService().update_identity(
        admin, identity, usage_permissions=[person(admin)]
    )
    service.update_configuration(member, agent.id, instructions="New instructions")
    agent.refresh_from_db()
    assert agent.instructions == "New instructions"
    assert agent.run_as_subject_id == identity.id
    service.update_configuration(
        member, agent.id, run_as_subject_type="auth.User", run_as_subject_id=identity.id
    )
    service.update_configuration(
        member, agent.id, run_as_subject_type=None, run_as_subject_id=None
    )
    agent.refresh_from_db()
    assert agent.run_as_subject_id is None


@pytest.mark.django_db
def test_copying_an_identity_binding_checks_the_current_usage_policy(data_fixture):
    """Copy permission alone cannot grant a new binding to a restricted identity."""
    from baserow.core.registries import ImportExportConfig

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=workspace)
    config = ImportExportConfig(
        include_permission_data=False, is_duplicate=True, copied_by=member
    )
    assert IdentityService().can_copy_binding(workspace, config, identity=identity)
    identity = (
        IdentityService()
        .update_identity(admin, identity, usage_permissions=[person(admin)])
        .identity
    )
    assert not IdentityService().can_copy_binding(workspace, config, identity=identity)
    identity = (
        IdentityService()
        .update_identity(admin, identity, usage_permissions=[person(member)])
        .identity
    )
    assert IdentityService().can_copy_binding(workspace, config, identity=identity)


@pytest.mark.django_db
@pytest.mark.parametrize("shared", [True, False])
def test_realtime_payload_omits_restricted_integration_details(
    data_fixture, mocker, shared
):
    """A broadcast shared by multiple actors cannot expose a restricted identity."""
    mock_broadcast_to_users = mocker.patch("baserow.ws.tasks.broadcast_to_users")
    from baserow.core.integrations.tasks import (
        broadcast_to_workspace_integration_users,
    )

    admin = data_fixture.create_user()
    allowed = data_fixture.create_user()
    denied = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[allowed, denied])
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityService().update_identity(
        admin, identity, usage_permissions=[person(allowed)]
    )
    application = (
        data_fixture.create_shared_application(workspace=workspace)
        if shared
        else data_fixture.create_builder_application(workspace=workspace)
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )
    from baserow.api.integrations.serializers import IntegrationSerializer

    payload = {
        "type": "integration_updated",
        "integration": integration_type_registry.get_serializer(
            integration, IntegrationSerializer
        ).data,
    }
    if shared:
        data_fixture.create_builder_application(workspace=workspace)
        broadcast_to_workspace_integration_users(
            workspace.id, payload, integration_type="local_baserow"
        )
    else:
        from baserow.core.integrations.object_scopes import IntegrationObjectScopeType
        from baserow.core.integrations.operations import ReadIntegrationOperationType
        from baserow.ws.tasks import broadcast_to_permitted_users

        broadcast_to_permitted_users(
            workspace.id,
            ReadIntegrationOperationType.type,
            IntegrationObjectScopeType.type,
            integration.id,
            payload,
        )
    delivered = {
        user_id: call.args[1]
        for call in mock_broadcast_to_users.call_args_list
        for user_id in call.args[0]
    }
    assert payload["integration"] == {"id": integration.id, "can_associate": False}
    assert delivered[allowed.id] == payload
    assert delivered[admin.id] == payload
    assert delivered[denied.id] == payload


@pytest.mark.django_db
@pytest.mark.parametrize("grant", ["denied", "selected", "everyone"])
@pytest.mark.parametrize("include_binding", [False, True])
def test_renaming_integration_preserves_retained_identity_access(
    api_client, data_fixture, grant, include_binding
):
    """Ordinary edits keep an existing identity binding after grant revocation."""
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace, role_uid="ADMIN")
    policy = {
        "denied": [person(admin)],
        "selected": [person(member)],
        "everyone": None,
    }[grant]
    IdentityService().update_identity(admin, identity, usage_permissions=policy)
    database = data_fixture.create_database_application(
        workspace=workspace, name="Private metadata canary"
    )
    data_fixture.create_database_table(database=database)
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity, name="Original name"
    )
    values = {"name": "Renamed integration"}
    if include_binding:
        values.update(
            authorized_subject_type="auth.User", authorized_subject_id=identity.id
        )
    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        values,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    integration.refresh_from_db()
    assert integration.authorized_subject_id == identity.id
    assert response.status_code == 200
    assert integration.name == "Renamed integration"
    if grant == "denied":
        assert response.data == {"id": integration.id, "can_associate": False}
    else:
        assert response.data["authorized_subject"]["id"] == identity.id
        assert database.name in str(response.data["context_data"])


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_owner_creation_rolls_back_if_dedicated_policy_cannot_be_saved(
    data_fixture, mocker, resource
):
    """A failed policy write must never leave a new default-open owner behind."""
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.integrations.handler import IntegrationHandler
    from baserow.core.integrations.models import Integration
    from baserow.core.models import User

    workspace = data_fixture.create_workspace()
    application = data_fixture.create_shared_application(workspace=workspace)
    model = (
        User.objects_and_identities if resource == "identity" else Integration.objects
    )
    before = model.count()
    policy_handler = (
        IdentityUsagePermissionsHandler
        if resource == "identity"
        else IntegrationUsagePermissionsHandler
    )
    mocker.patch.object(
        policy_handler,
        "set",
        side_effect=RuntimeError("Policy write failed"),
    )
    with pytest.raises(RuntimeError, match="Policy write failed"):
        if resource == "identity":
            IdentityHandler().create_identity(
                workspace, name="Must roll back", usage_permissions=[]
            )
        else:
            IntegrationHandler().create_integration(
                integration_type_registry.get("local_baserow"),
                application,
                name="Must roll back",
                usage_permissions=[],
            )
    assert model.count() == before


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_shared_policy_manager_invalidates_cached_owner_configuration(
    data_fixture, resource
):
    """Reusing an owner must reflect policy creation, replacement and removal."""
    from baserow.core.identities.models import IdentityUsagePermissions
    from baserow.core.integrations.models import IntegrationUsagePermissions

    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(members=[member])
    if resource == "identity":
        owner = data_fixture.create_identity(workspace=workspace)
        model = IdentityUsagePermissions
        policy_handler = IdentityUsagePermissionsHandler
    else:
        owner = data_fixture.create_local_baserow_integration(
            application=data_fixture.create_shared_application(workspace=workspace),
            user=member,
        )
        model = IntegrationUsagePermissions
        policy_handler = IntegrationUsagePermissionsHandler

    # Cache absence first, then reuse the same owner across all policy transitions.
    assert policy_handler.get(owner) is None
    other = data_fixture.create_user()
    policy_handler.set(owner, [person(other)])
    assert policy_handler.get(owner) == [person(other)]
    assert not association_allowed(owner, member)
    policy_handler.set(owner, [person(member)])
    assert policy_handler.get(owner) == [person(member)]
    assert association_allowed(owner, member)
    policy_handler.set(owner, [])
    assert policy_handler.get(owner) is None
    assert association_allowed(owner, member)
    assert not model.objects.exists()


@pytest.mark.django_db
def test_agent_action_retains_shared_integration_after_association_revocation(
    data_fixture,
):
    """Existing action bindings survive revocation, while new actions cannot bind."""
    from baserow.contrib.agent.action_tools.service import AgentActionService

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    agent = data_fixture.create_agent_application(workspace=workspace)
    shared = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_smtp_integration(application=shared)
    service = AgentActionService()
    action = service.create_action(
        member,
        agent.id,
        "smtp_email",
        service_values={
            "integration_id": integration.id,
            "use_instance_smtp_settings": False,
        },
    )
    IntegrationUsagePermissionsHandler.set(integration, [person(admin)])
    service.update_action(
        member,
        agent.id,
        action.id,
        service_values={
            "integration_id": integration.id,
            "subject": "'Updated subject'",
        },
    )
    action.refresh_from_db()
    assert action.service.integration_id == integration.id
    assert action.service.specific.subject["formula"] == "'Updated subject'"
    with pytest.raises(PermissionException):
        service.create_action(
            member,
            agent.id,
            "smtp_email",
            service_values={
                "integration_id": integration.id,
                "use_instance_smtp_settings": False,
            },
        )


@pytest.mark.django_db
@pytest.mark.parametrize("include_integration", [False, True])
def test_database_button_retains_integration_after_association_revocation(
    data_fixture, include_integration
):
    """Button edits retain configured credentials without granting new associations."""
    from baserow.contrib.database.workflow_actions.models import (
        CoreSMTPEmailWorkflowAction,
    )
    from baserow.contrib.database.workflow_actions.registries import (
        database_workflow_action_type_registry,
    )
    from baserow.contrib.integrations.core.models import CoreSMTPEmailService

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    field = data_fixture.create_button_field(table=table)
    shared = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_smtp_integration(application=shared)
    service = data_fixture.create_service(
        CoreSMTPEmailService, integration=integration, use_instance_smtp_settings=False
    )
    action = data_fixture.create_database_workflow_action(
        CoreSMTPEmailWorkflowAction, field=field, service=service
    )
    IntegrationUsagePermissionsHandler.set(integration, [person(admin)])
    values = {"subject": "'Updated button subject'"}
    if include_integration:
        values["integration_id"] = integration.id
    action_type = database_workflow_action_type_registry.get("smtp_email")
    action_type.prepare_values({"service": values}, member, action)
    service.refresh_from_db()
    assert service.integration_id == integration.id
    assert service.subject["formula"] == "'Updated button subject'"
    with pytest.raises(PermissionException):
        action_type.prepare_values(
            {
                "field": field,
                "service": {
                    "integration_id": integration.id,
                    "use_instance_smtp_settings": False,
                },
            },
            member,
        )


@pytest.mark.django_db
@pytest.mark.parametrize("shared", [False, True])
def test_selector_minimizes_forbidden_references_and_preserves_management(
    api_client, data_fixture, shared
):
    """Forbidden entries expose only IDs; administrators retain complete details."""
    admin, admin_token = data_fixture.create_user_and_token()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    owner = (
        data_fixture.create_shared_application(workspace=workspace)
        if shared
        else builder
    )
    identity = data_fixture.create_identity(
        workspace=workspace, name="Private identity canary"
    )
    IdentityUsagePermissionsHandler.set(identity, [person(admin)])
    used = data_fixture.create_local_baserow_integration(
        application=owner, authorized_identity=identity, name="Private used canary"
    )
    unused = data_fixture.create_local_baserow_integration(
        application=owner, authorized_identity=identity, name="Private unused canary"
    )
    service = data_fixture.create_local_baserow_list_rows_service(integration=used)
    data_fixture.create_builder_data_source(builder=builder, service=service)
    url = f"/api/application/{builder.id}/{'workspace-integrations' if shared else 'integrations'}/"
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == 200
    choices = response.json()["integrations"] if shared else response.json()
    assert choices == [
        {"id": used.id, "can_associate": False},
        {"id": unused.id, "can_associate": False},
    ]
    assert "canary" not in str(choices)
    IdentityUsagePermissionsHandler.set(identity, [person(member)])
    response = api_client.get(
        f"/api/application/{owner.id}/integrations/",
        HTTP_AUTHORIZATION=f"JWT {admin_token}",
    )
    assert response.status_code == 200
    assert {item["name"] for item in response.json()} == {used.name, unused.name}


@pytest.mark.django_db
def test_agent_configuration_minimizes_retained_forbidden_identity(data_fixture):
    from baserow.contrib.agent.api.serializers import AgentConfigurationSerializer
    from baserow.contrib.agent.service import AgentService

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=workspace, name="Identity canary")
    agent = data_fixture.create_agent_application(workspace=workspace)
    service = AgentService()
    service.update_configuration(
        admin, agent.id, run_as_subject_type="auth.User", run_as_subject_id=identity.id
    )
    IdentityUsagePermissionsHandler.set(identity, [person(admin)])
    configuration = service.handler.get_configuration(
        service.handler.get_agent(agent.id)
    )
    payload = AgentConfigurationSerializer(
        service.get_configuration(member, agent.id)
    ).data
    assert payload["run_as"] == {"id": identity.id, "can_associate": False}
    assert list(service.get_run_as_identities(member, agent.id)) == []
    assert configuration.run_as.can_associate is None
    assert (
        AgentConfigurationSerializer(configuration).data["run_as"]["name"]
        == identity.first_name
    )

    IdentityUsagePermissionsHandler.set(identity, [person(member)])
    for actor in (member, admin):
        allowed = AgentConfigurationSerializer(
            service.get_configuration(actor, agent.id)
        ).data["run_as"]
        assert allowed["id"] == identity.id
        assert allowed["name"] == identity.first_name
        assert "can_associate" not in allowed


@pytest.mark.django_db
def test_workspace_administrators_always_have_delegation_access(data_fixture):
    """Explicit exclusions cannot block an active workspace administrator."""
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.models import WorkspaceUser

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    outsider = data_fixture.create_user(is_staff=True)
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = IdentityService().create_identity(
        admin, workspace, name="Restricted", usage_permissions=[person(member)]
    )
    shared = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared,
        authorized_identity=identity,
        usage_permissions=[person(member)],
    )
    assert identity in IdentityService().list_identities(
        admin, workspace, for_selection=True
    )
    assert association_allowed(integration, admin)
    assert (
        IntegrationSerializer(
            IntegrationService().get_integration(admin, integration.id),
            context={"user": admin},
        ).data["can_associate"]
        is True
    )
    assert not association_allowed(integration, outsider)
    admin.is_active = False
    assert not association_allowed(integration, admin)
    admin.is_active = True
    membership = WorkspaceUser.objects.get(workspace=workspace, user=admin)
    membership.permissions = "MEMBER"
    membership.save()
    assert not association_allowed(integration, admin)
    membership.permissions = "ADMIN"
    membership.save()
    assert association_allowed(integration, admin)


@pytest.mark.django_db
@pytest.mark.parametrize("polymorphic", [False, True])
def test_integration_read_preloads_association_inputs_for_serialization(
    data_fixture,
    django_assert_max_num_queries,
    django_assert_num_queries,
    polymorphic,
):
    """Both serializers check the current user without any additional queries."""
    from baserow.api.integrations.serializers import (
        IntegrationSerializer,
        PolymorphicIntegrationSerializer,
    )
    from baserow.core.cache import local_cache
    from baserow.core.integrations.handler import IntegrationHandler

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    excluded = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member, excluded])
    shared = data_fixture.create_shared_application(workspace=workspace)
    for name in ["First", "Second"]:
        data_fixture.create_smtp_integration(
            application=shared, name=name, usage_permissions=[person(member)]
        )
    integrations = list(IntegrationHandler().get_integrations(application=shared))
    serializer_class = (
        PolymorphicIntegrationSerializer if polymorphic else IntegrationSerializer
    )

    # One shared actor-role read and one shared delegate-name lookup.
    with local_cache.context():
        with django_assert_max_num_queries(20):
            response_instances = IntegrationService().get_integrations(member, shared)
            context = {"user": member}
        with django_assert_num_queries(0):
            allowed = serializer_class(
                response_instances, many=True, context=context
            ).data
    assert [entry["name"] for entry in allowed] == ["First", "Second"]
    assert all(entry["can_associate"] for entry in allowed)

    # Preparing the same sources for another actor cannot inherit their decisions.
    with local_cache.context():
        with django_assert_max_num_queries(20):
            response_instances = IntegrationService().get_integrations(excluded, shared)
            context = {"user": excluded}
        with django_assert_num_queries(0):
            denied = serializer_class(
                response_instances, many=True, context=context
            ).data
    assert denied == [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]


@pytest.mark.parametrize("polymorphic", [False, True])
@pytest.mark.parametrize("allowed", [False, True])
@pytest.mark.django_db
def test_association_check_precedes_integration_type_resolution(
    data_fixture, mocker, polymorphic, allowed
):
    """Both paths check once and only resolve the type for permitted responses."""
    from baserow.api.integrations.serializers import (
        IntegrationSerializer,
        PolymorphicIntegrationSerializer,
    )

    user = data_fixture.create_user()
    integration = data_fixture.create_smtp_integration()
    serializer_class = (
        PolymorphicIntegrationSerializer if polymorphic else IntegrationSerializer
    )
    serializer = serializer_class(integration, context={"user": user})
    check = mocker.patch.object(
        IntegrationService, "can_associate", return_value=allowed
    )
    resolve = mocker.spy(
        serializer, "get_type_from_instance" if polymorphic else "get_type"
    )

    payload = serializer.data

    check.assert_called_once_with(user, integration)
    if allowed:
        resolve.assert_called_once()
        assert payload["type"] == integration.get_type().type
        assert payload["can_associate"] is True
    else:
        resolve.assert_not_called()
        assert payload == {"id": integration.id, "can_associate": False}


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_local_baserow_authorization_serialization_batches_distinct_identities(
    data_fixture, django_assert_max_num_queries, django_assert_num_queries, count
):
    """Policy, membership and actor-role reads stay fixed for distinct subjects."""
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.contrib.integrations.local_baserow.integration_types import (
        AuthorizedSubjectSerializerField,
    )
    from baserow.core.cache import local_cache
    from baserow.core.integrations.handler import IntegrationHandler

    class AuthorizationSerializer(IntegrationSerializer):
        authorized_subject = AuthorizedSubjectSerializerField(
            source="authorized_subject_including_trash", read_only=True
        )

        class Meta(IntegrationSerializer.Meta):
            fields = (*IntegrationSerializer.Meta.fields, "authorized_subject")

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    excluded = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member, excluded])
    builder = data_fixture.create_builder_application(workspace=workspace)
    for _ in range(count):
        identity = data_fixture.create_identity(workspace=workspace)
        IdentityUsagePermissionsHandler.set(identity, [person(member)])
        data_fixture.create_local_baserow_integration(
            application=builder, authorized_identity=identity
        )
    integrations = list(IntegrationHandler().get_integrations(application=builder))

    # Active/display subject batches and one joined membership/policy batch stay
    # fixed as the number of identities grows. Service access and polymorphic
    # reads add fixed overhead; serialization itself does not query.
    with local_cache.context():
        with django_assert_max_num_queries(14):
            response_instances = IntegrationService().get_integrations(member, builder)
            context = {"user": member}
        with django_assert_num_queries(0):
            payload = AuthorizationSerializer(
                response_instances, many=True, context=context
            ).data
    assert len(payload) == count
    assert all(entry["can_associate"] for entry in payload)
    assert all(
        entry["authorized_subject"]["user_type"] == "identity" for entry in payload
    )

    # A new request cannot inherit permission inputs from another actor.
    with local_cache.context():
        with django_assert_max_num_queries(12):
            response_instances = IntegrationService().get_integrations(
                excluded, builder
            )
            context = {"user": excluded}
        with django_assert_num_queries(0):
            denied = AuthorizationSerializer(
                response_instances, many=True, context=context
            ).data
    assert denied == [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("cache_enabled", [True, False])
def test_integration_list_permissions_remain_fresh_between_requests(
    api_client, data_fixture, shared, settings, cache_enabled
):
    """Bulk-prepared identity policies must be reread by the next list request."""
    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    owner = (
        data_fixture.create_shared_application(workspace=workspace)
        if shared
        else builder
    )
    identities = [data_fixture.create_identity(workspace=workspace) for _ in range(2)]
    integrations = []
    for identity in identities:
        IdentityUsagePermissionsHandler.set(identity, [person(admin)])
        integrations.append(
            data_fixture.create_local_baserow_integration(
                application=owner, authorized_identity=identity
            )
        )
    url = f"/api/application/{builder.id}/{'workspace-integrations' if shared else 'integrations'}/"

    def list_integrations():
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
        assert response.status_code == 200
        return response.json()["integrations"] if shared else response.json()

    expected_denied = [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]
    assert list_integrations() == expected_denied
    for identity in identities:
        IdentityUsagePermissionsHandler.set(identity, [person(member)])
    allowed = list_integrations()
    assert all(entry["can_associate"] for entry in allowed)
    assert [entry["authorized_subject"]["id"] for entry in allowed] == [
        identity.id for identity in identities
    ]
    for identity in identities:
        IdentityUsagePermissionsHandler.set(identity, [person(admin)])
    assert list_integrations() == expected_denied


@pytest.mark.django_db
@pytest.mark.parametrize("cache_enabled", [True, False])
def test_preloaded_identity_permission_data_survives_same_request_mutations(
    data_fixture, settings, cache_enabled
):
    """Policy writes through another owner and membership saves refresh cached inputs."""
    from baserow.core.cache import local_cache
    from baserow.core.models import User, WorkspaceUser

    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(identity, [person(member)])
    data_fixture.create_local_baserow_integration(
        application=builder, authorized_identity=identity
    )
    with local_cache.context():
        integration = list(IntegrationService().get_integrations(member, builder))[0]
        subject = integration.authorized_subject
        assert association_allowed(subject, member)
        assert IntegrationService.can_associate(member, integration)
        other_instance = User.objects_and_identities.get(pk=identity.pk)
        IdentityUsagePermissionsHandler.set(other_instance, [person(admin)])
        assert not association_allowed(subject, member)
        assert not IntegrationService.can_associate(member, integration)
        IdentityUsagePermissionsHandler.set(other_instance, [person(member)])
        assert association_allowed(subject, member)
        IdentityUsagePermissionsHandler.set(other_instance, [person(admin)])
        assert not association_allowed(subject, member)
        membership = WorkspaceUser.objects.get(user=member, workspace=workspace)
        membership.permissions = "ADMIN"
        membership.save()
        assert association_allowed(subject, member)
        membership.permissions = "MEMBER"
        membership.save()
        assert not association_allowed(subject, member)


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_delegate_names_are_loaded_once_for_distinct_response_policies(
    data_fixture, django_assert_num_queries, count
):
    """Distinct delegates and repeated missing references share one bulk lookup."""
    from baserow.api.usage_permissions.serializers import UsagePermissionsField
    from baserow.core.cache import local_cache

    delegates = [
        data_fixture.create_user(first_name=f"Delegate {i}") for i in range(count)
    ]
    missing = {"subject_type": "auth.User", "subject_id": 999999999}
    unknown = {"subject_type": "missing.Type", "subject_id": 999999998}
    policies = [[person(delegate), missing, unknown] for delegate in delegates]
    field = UsagePermissionsField(read_only=True)
    with local_cache.context():
        with django_assert_num_queries(1):
            UsagePermissions.subjects(
                [entry for policy in policies for entry in policy], with_cache=True
            )
        with django_assert_num_queries(0):
            payloads = [field.to_representation(policy) for policy in policies]
    for delegate, payload in zip(delegates, payloads):
        assert payload == [
            {**person(delegate), "subject_name": delegate.first_name},
            {**missing, "subject_name": str(missing["subject_id"])},
            {**unknown, "subject_name": str(unknown["subject_id"])},
        ]


@pytest.mark.django_db
@pytest.mark.parametrize("for_selection", [False, True])
@pytest.mark.parametrize("page", [1, 2])
def test_identity_list_preloads_delegate_names_only_for_current_page(
    api_client, data_fixture, for_selection, page
):
    """Pagination limits both the identity response and its delegate-name query."""
    import re

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    admin, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin)
    delegates = [data_fixture.create_user(first_name=f"Delegate {i}") for i in range(2)]
    identities = [
        data_fixture.create_identity(workspace=workspace, name=f"Identity {i}")
        for i in range(2)
    ]
    for identity, delegate in zip(identities, delegates):
        IdentityUsagePermissionsHandler.set(identity, [person(admin), person(delegate)])
    with CaptureQueriesContext(connection) as queries:
        response = api_client.get(
            reverse("api:identities:workspace", kwargs={"workspace_id": workspace.id}),
            {"size": 1, "page": page, "for_selection": for_selection},
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == 200
    results = response.json()["results"]
    assert [identity["id"] for identity in results] == [identities[page - 1].id]
    assert results[0]["usage_permissions"] == [
        {**person(admin), "subject_name": admin.first_name},
        {**person(delegates[page - 1]), "subject_name": delegates[page - 1].first_name},
    ]
    queried_subject_ids = [
        {int(value.strip()) for value in match.split(",")}
        for query in queries.captured_queries
        for match in re.findall(r'"auth_user"\."id" IN \((\d[\d, ]*)\)', query["sql"])
    ]
    assert queried_subject_ids.count({admin.id, delegates[page - 1].id}) == 1
    assert not any(delegates[2 - page].id in ids for ids in queried_subject_ids)


@pytest.mark.django_db
def test_response_snapshots_do_not_contaminate_sources_or_other_actors(data_fixture):
    """Two viewers can serialize the same integration without sharing decisions."""
    from baserow.api.integrations.serializers import (
        PolymorphicIntegrationSerializer,
    )
    from baserow.core.cache import local_cache

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(
        workspace=workspace, name="Private identity"
    )
    IdentityUsagePermissionsHandler.set(identity, [person(admin)])
    integration = data_fixture.create_local_baserow_integration(
        application=builder, authorized_identity=identity
    )
    # The polymorphic cached property may already point at the source instance.
    assert integration.specific is integration
    with local_cache.context():
        denied = IntegrationService().get_integration(member, integration.id)
        allowed = IntegrationService().get_integration(admin, integration.id)
        assert denied.specific is denied
        assert allowed.specific is allowed
        assert not hasattr(integration, "can_associate")
        assert not hasattr(integration.authorized_subject, "can_associate")
        assert PolymorphicIntegrationSerializer(
            denied, context={"user": member}
        ).data == {
            "id": integration.id,
            "can_associate": False,
        }
        payload = PolymorphicIntegrationSerializer(denied, context={"user": admin}).data
        assert payload["can_associate"] is True
        assert payload["authorized_subject"]["first_name"] == identity.first_name
        assert not hasattr(allowed, "can_associate")
        assert not hasattr(denied, "can_associate")
        assert PolymorphicIntegrationSerializer(integration).data == {
            "id": integration.id,
            "can_associate": False,
        }
        assert "can_associate" not in payload["authorized_subject"]
        assert not hasattr(allowed.authorized_subject_including_trash, "can_associate")
        assert not hasattr(denied.authorized_subject_including_trash, "can_associate")


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_actor_integration_reads_resolve_base_queryset_with_polymorphic_iterator(
    data_fixture, django_assert_max_num_queries, count
):
    """Base integration rows resolve subtypes in bulk before plain serialization."""
    from baserow.api.integrations.serializers import (
        PolymorphicIntegrationSerializer,
    )
    from baserow.core.integrations.handler import IntegrationHandler

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    for i in range(count):
        data_fixture.create_smtp_integration(application=application, name=f"SMTP {i}")
    raw = list(IntegrationHandler().get_integrations(application=application))
    assert all(not hasattr(integration, "can_associate") for integration in raw)
    with django_assert_max_num_queries(20):
        integrations = IntegrationService().get_integrations(user, application)
        payload = PolymorphicIntegrationSerializer(
            integrations,
            many=True,
            context={"user": user},
        ).data
    assert len(payload) == count
    assert all(item["type"] == "smtp" and item["can_associate"] for item in payload)


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
@pytest.mark.parametrize("stale_kind", ["former_member", "deleted_user"])
def test_updates_retain_stale_delegates_but_reject_new_invalid_references(
    api_client, data_fixture, resource, stale_kind
):
    """Round-tripped restrictions survive stale delegates until explicitly removed."""
    from baserow.core.models import WorkspaceUser

    admin, token = data_fixture.create_user_and_token()
    former = data_fixture.create_user()
    observer = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[former, observer])
    if resource == "identity":
        owner = data_fixture.create_identity(workspace=workspace)
        handler = IdentityUsagePermissionsHandler
        url = reverse("api:identities:item", kwargs={"identity_id": owner.id})
    else:
        owner = data_fixture.create_smtp_integration(
            application=data_fixture.create_shared_application(workspace=workspace)
        )
        handler = IntegrationUsagePermissionsHandler
        url = reverse("api:integrations:item", kwargs={"integration_id": owner.id})
    policy = [person(former)]
    handler.set(owner, policy)
    if stale_kind == "former_member":
        WorkspaceUser.objects.get(user=former, workspace=workspace).delete()
    else:
        former.delete()
    with pytest.raises(ValidationError):
        UsagePermissions.validate(policy, workspace)

    def patch(values):
        return api_client.patch(
            url, values, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
        )

    # Omitting the policy and round-tripping it are both valid metadata edits.
    renamed = patch({"name": "Renamed once"})
    assert renamed.status_code == 200
    assert renamed.json()["usage_permissions"] is not None
    owner.refresh_from_db()
    assert handler.get(owner) == policy
    response = patch({"name": "Renamed twice", "usage_permissions": policy})
    assert response.status_code == 200, response.json()
    assert [
        {key: entry[key] for key in ("subject_type", "subject_id")}
        for entry in response.json()["usage_permissions"]
    ] == policy
    assert handler.get(owner) == policy
    assert not association_allowed(owner, observer)
    assert association_allowed(owner, admin)
    outside = data_fixture.create_user()
    identity = data_fixture.create_identity(workspace=workspace)
    for invalid in [
        person(outside),
        person(identity),
        {"subject_type": "auth.User", "subject_id": 999999999},
    ]:
        response = patch({"usage_permissions": [*policy, invalid]})
        assert response.status_code == 400
        owner.refresh_from_db()
        assert handler.get(owner) == policy
    if stale_kind == "former_member":
        data_fixture.create_user_workspace(
            user=former, workspace=workspace, permissions="MEMBER"
        )
        assert association_allowed(owner, former)
    # Clearing is intentional: stale references are never silently dropped to Everyone.
    response = patch({"usage_permissions": []})
    assert response.status_code == 200
    assert response.json()["usage_permissions"] is None
    owner.refresh_from_db()
    assert handler.get(owner) is None


@pytest.mark.django_db
@pytest.mark.parametrize("cache_enabled", [True, False])
def test_handler_bulk_subject_lookup_preserves_missing_and_trash_semantics(
    data_fixture, settings, django_assert_num_queries, cache_enabled
):
    """The handler shares typed data while preserving active/display-only lookups."""
    from baserow.core.cache import local_cache
    from baserow.core.handler import CoreHandler

    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    user = data_fixture.create_user()
    identity = data_fixture.create_identity()
    identity.profile.trashed = True
    identity.profile.save()
    active = ("auth.User", user.id)
    trashed = ("auth.User", identity.id)
    missing = ("auth.User", 999999999)
    unknown = ("missing.Subject", user.id)
    ephemeral = ("anonymous", user.id)
    references = [active, active, trashed, missing, unknown, ephemeral]
    with local_cache.context():
        with django_assert_num_queries(1):
            subjects = CoreHandler().get_subjects(references)
        assert subjects == {
            active: user,
            trashed: None,
            missing: None,
            unknown: None,
            ephemeral: None,
        }
        with django_assert_num_queries(0 if cache_enabled else 1):
            assert CoreHandler().get_subjects(references) == subjects
        with django_assert_num_queries(1):
            display = CoreHandler().get_subjects(references, include_trash=True)
        assert display == {
            active: user,
            trashed: identity,
            missing: None,
            unknown: None,
            ephemeral: None,
        }
        with django_assert_num_queries(0 if cache_enabled else 1):
            assert CoreHandler().get_subjects(references, include_trash=True) == display
    # A subsequent request observes current rows rather than a cached missing result.
    identity.profile.trashed = False
    identity.profile.save()
    with local_cache.context():
        assert CoreHandler().get_subjects([trashed])[trashed] == identity


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_user_delegate_capability_batches_mixed_user_kinds(
    data_fixture, django_assert_num_queries, count
):
    """Humans and identities share a model but have distinct delegate capabilities."""
    from baserow.core.models import User
    from baserow.core.registries import subject_type_registry

    workspace = data_fixture.create_workspace()
    humans = [data_fixture.create_user(workspace=workspace) for _ in range(count)]
    identities = [
        data_fixture.create_identity(workspace=workspace) for _ in range(count)
    ]
    outsider = data_fixture.create_user()
    ids = [subject.id for pair in zip(humans, identities) for subject in pair] + [
        outsider.id
    ]
    subjects_by_id = User.objects_and_identities.in_bulk(ids)
    subjects = [subjects_by_id[subject_id] for subject_id in ids]
    user_type = subject_type_registry.get("auth.User")
    # One profile batch for dispatch and one human membership batch, regardless
    # of the number of identities, whose capability does not query memberships.
    with django_assert_num_queries(2):
        eligible = user_type.are_valid_usage_delegates(subjects, workspace)
    assert eligible == [value for _ in range(count) for value in (True, False)] + [
        False
    ]
    assert all(user_type.are_in_workspace(identities, workspace))
    UsagePermissions.validate([person(user) for user in humans], workspace)
    with pytest.raises(ValidationError):
        UsagePermissions.validate([person(humans[0]), person(identities[0])], workspace)


@pytest.mark.django_db
def test_uncached_subject_reads_do_not_replace_cached_snapshots(data_fixture, settings):
    """Fresh validation reads bypass cached subjects and cached missing references."""
    from baserow.core.cache import local_cache
    from baserow.core.handler import CoreHandler
    from baserow.core.models import User

    settings.BASEROW_USE_LOCAL_CACHE = True
    user = data_fixture.create_user(first_name="Before")
    reference = ("auth.User", user.id)
    missing = ("auth.User", 999999900)
    with local_cache.context():
        cached = CoreHandler.get_subjects([reference, missing])
        display = CoreHandler.get_subjects([reference], include_trash=True)
        assert cached[missing] is None
        User.objects_and_identities.filter(id=user.id).update(first_name="After")
        created = data_fixture.create_user(id=missing[1])
        fresh = CoreHandler.get_subjects([reference, missing], with_cache=False)
        assert fresh[reference].first_name == "After"
        assert fresh[missing] == created
        assert (
            CoreHandler.get_subjects([reference, missing])[reference].first_name
            == "Before"
        )
        assert CoreHandler.get_subjects([missing])[missing] is None
        assert (
            CoreHandler.get_subjects([reference], include_trash=True)[reference]
            is display[reference]
        )
        assert display[reference].first_name == "Before"
    with local_cache.context():
        current = CoreHandler.get_subjects([reference, missing])
        assert current[reference].first_name == "After"
        assert current[missing] == created


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["workspace", "deletion"])
def test_delegate_validation_ignores_primed_subject_cache(data_fixture, change):
    """Cached name-display data must never authorize a new invalid delegate."""
    from baserow.core.cache import local_cache
    from baserow.core.models import WorkspaceUser

    workspace = data_fixture.create_workspace()
    user = data_fixture.create_user(workspace=workspace)
    policy = [person(user)]
    with local_cache.context():
        UsagePermissions.subjects(policy, with_cache=True)
        UsagePermissions.validate(policy, workspace)
        if change == "workspace":
            membership = WorkspaceUser.objects.get(user=user, workspace=workspace)
            membership.workspace = data_fixture.create_workspace()
            membership.save()
        else:
            user.delete()
        with pytest.raises(ValidationError):
            UsagePermissions.validate(policy, workspace)


@pytest.mark.django_db
@pytest.mark.parametrize("materialized", [False, True])
def test_identity_handler_loads_only_bounded_page_without_replacing_instances(
    data_fixture, django_assert_num_queries, materialized
):
    """Raw bounded reads batch policies; materialized pages keep identity and order."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.models import User

    workspace = data_fixture.create_workspace()
    delegate = data_fixture.create_user(workspace=workspace)
    identities = [data_fixture.create_identity(workspace=workspace) for _ in range(3)]
    for identity in identities:
        IdentityUsagePermissionsHandler.set(identity, [person(delegate)])
    queryset = User.objects_and_identities.filter(
        pk__in=[identity.id for identity in identities]
    ).order_by("-id")[:2]
    page = list(queryset) if materialized else queryset
    # An unjoined identity query, one policy prefetch and one delegate batch;
    # materialized input has already paid for the identity query.
    with local_cache.context(), django_assert_num_queries(2 if materialized else 3):
        result = IdentityHandler.get_identities(base_queryset=page)
    assert [identity.id for identity in result] == [
        identity.id for identity in reversed(identities[1:])
    ]
    if materialized:
        assert all(result[index] is identity for index, identity in enumerate(page))


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_handlers_preload_policy_subjects_for_serialization(
    data_fixture, django_assert_num_queries, resource, mocker
):
    """Names use preloaded subjects without extra queries or changes to stored policies."""
    from baserow.api.identities.serializers import IdentitySerializer
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.identities.handler import IdentityHandler

    admin = data_fixture.create_user()
    delegate = data_fixture.create_user(first_name="Delegate")
    workspace = data_fixture.create_workspace(user=admin, members=[delegate])
    if resource == "identity":
        owner = data_fixture.create_identity(workspace=workspace)
        handler = IdentityUsagePermissionsHandler
        serializer = IdentitySerializer
    else:
        owner = data_fixture.create_smtp_integration(
            application=data_fixture.create_shared_application(workspace=workspace)
        )
        handler = IntegrationUsagePermissionsHandler
        serializer = IntegrationSerializer
    policy = [person(delegate)]
    handler.set(owner, policy)
    if resource == "identity":
        response = IdentityHandler().get_identity(
            owner.id, IdentityHandler().get_queryset(workspace)
        )
    else:
        check = mocker.spy(IntegrationService, "get_association_permissions")
        response = IntegrationService().get_integration(admin, owner.id)
        check.assert_not_called()
    context = {"user": admin}
    expected = [{**person(delegate), "subject_name": "Delegate"}]
    output = serializer(response, context=context)
    with django_assert_num_queries(0):
        field = output.fields["usage_permissions"]
        assert field.to_representation(field.get_attribute(response)) == expected
    assert output.data["usage_permissions"] == expected
    if resource == "integration":
        check.assert_called_once_with(admin, [response])
    assert handler.get(response) == policy
    assert policy == [person(delegate)]
    assert (
        handler.policy_model.objects.filter(
            **{handler.policy_model.owner_field_name: owner}
        )
        .values_list("subjects", flat=True)
        .get()
        == policy
    )
    handler.set(response, None)
    assert serializer(response, context=context).data["usage_permissions"] is None
    handler.set(response, policy)
    assert serializer(response, context=context).data["usage_permissions"] == expected


@pytest.mark.django_db
def test_identity_permission_reads_preserve_stale_input_snapshots(
    data_fixture, django_assert_num_queries
):
    """Fresh permission inputs must not replace the caller's ORM relation snapshots."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.models import User, WorkspaceUser

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    original_workspace = data_fixture.create_workspace(user=admin)
    current_workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=original_workspace)
    original_policy = [person(admin)]
    IdentityUsagePermissionsHandler.set(identity, original_policy)
    snapshot = IdentityHandler._identities().get(pk=identity.pk)
    original_membership = IdentityHandler.get_workspace_user(snapshot)
    membership = WorkspaceUser.objects_and_identities_and_trash.get(
        pk=original_membership.pk
    )
    membership.workspace = current_workspace
    membership.save()
    other_instance = User.objects_and_identities.get(pk=identity.pk)
    IdentityUsagePermissionsHandler.set(other_instance, [person(member)])

    with local_cache.context():
        assert association_allowed(snapshot, member)
        with django_assert_num_queries(0):
            assert association_allowed(snapshot, member)
        assert snapshot.identity_usage_permissions.subjects == original_policy
        assert IdentityHandler.get_workspace_user(snapshot) is original_membership
        assert IdentityHandler.get_workspace(snapshot) == original_workspace


@pytest.mark.django_db
@pytest.mark.parametrize("membership_count", [0, 2])
def test_identity_permission_reads_reject_invalid_current_membership_count(
    data_fixture, membership_count
):
    """A previously valid prefetched membership cannot conceal invalid current state."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.models import WorkspaceUser

    admin = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin)
    identity = data_fixture.create_identity(workspace=workspace)
    snapshot = IdentityHandler._identities().get(pk=identity.pk)
    original_membership = IdentityHandler.get_workspace_user(snapshot)
    if membership_count == 0:
        WorkspaceUser.objects_and_identities_and_trash.filter(user=identity).delete()
    else:
        data_fixture.create_user_workspace(
            user=identity,
            workspace=data_fixture.create_workspace(user=admin),
            permissions="MEMBER",
        )
    with local_cache.context():
        from baserow.core.handler import CoreHandler

        assert not CoreHandler().check_permissions(
            admin,
            "identity.associate",
            workspace=workspace,
            context=original_membership,
            raise_permission_exceptions=False,
        )
    assert IdentityHandler.get_workspace_user(snapshot) is original_membership


@pytest.mark.django_db
@pytest.mark.parametrize("trashed", [False, True])
@pytest.mark.parametrize("actor_kind", ["allowed", "denied", "admin"])
def test_integration_eligibility_covers_active_and_trashed_identity_policies(
    data_fixture, trashed, actor_kind
):
    """One integration-level decision covers identity disclosure without enabling execution."""
    from baserow.api.integrations.serializers import (
        PolymorphicIntegrationSerializer,
    )
    from baserow.core.cache import local_cache
    from baserow.core.services.exceptions import (
        ServiceImproperlyConfiguredDispatchException,
    )

    admin = data_fixture.create_user()
    allowed = data_fixture.create_user()
    denied = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[allowed, denied])
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(identity, [person(allowed)])
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        integration=integration
    )
    identity.profile.trashed = trashed
    identity.profile.save()
    actor = {"allowed": allowed, "denied": denied, "admin": admin}[actor_kind]
    with local_cache.context():
        response = IntegrationService().get_integration(actor, integration.id)
        payload = PolymorphicIntegrationSerializer(
            response, context={"user": actor}
        ).data
        if actor_kind == "denied":
            assert payload == {"id": integration.id, "can_associate": False}
        else:
            assert payload["can_associate"] is True
            assert payload["authorized_subject"]["id"] == identity.id
            assert payload["authorized_subject"]["trashed"] is trashed
            assert "can_associate" not in payload["authorized_subject"]
        assert integration.authorized_subject_including_trash.id == identity.id
        service_type = LocalBaserowListRowsUserServiceType()
        if trashed:
            assert integration.authorized_subject is None
            with pytest.raises(
                ServiceImproperlyConfiguredDispatchException, match="trashed"
            ):
                service_type.get_acting_user(service, FakeDispatchContext())
        else:
            assert integration.authorized_subject.id == identity.id
            assert (
                service_type.get_acting_user(service, FakeDispatchContext()).id
                == identity.id
            )


@pytest.mark.django_db
@pytest.mark.parametrize("cache_enabled", [False, True])
def test_association_operations_batch_mixed_actors_without_cache_n_plus_one(
    data_fixture, settings, cache_enabled
):
    """The registered chain keeps SQL fixed for one or twenty identity bindings."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from baserow.core.cache import local_cache
    from baserow.core.handler import CoreHandler
    from baserow.core.types import PermissionCheck

    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    admin = data_fixture.create_user()
    allowed = data_fixture.create_user()
    denied = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[allowed, denied])
    application = data_fixture.create_builder_application(workspace=workspace)
    integrations = []
    for _ in range(20):
        identity = data_fixture.create_identity(workspace=workspace)
        IdentityUsagePermissionsHandler.set(identity, [person(allowed)])
        integrations.append(
            data_fixture.create_local_baserow_integration(
                application=application, authorized_identity=identity
            )
        )
    counts = []
    for size in (1, 1, 20):
        checks = [
            PermissionCheck(actor, "application.integration.associate", integration)
            for integration in integrations[:size]
            for actor in (allowed, denied)
        ]
        with local_cache.context(), CaptureQueriesContext(connection) as captured:
            decisions = CoreHandler().check_multiple_permissions(
                checks, workspace=workspace
            )
        assert all(decisions[check] is (check.actor == allowed) for check in checks)
        counts.append(len(captured))
    assert counts[1] == counts[2]


@pytest.mark.django_db
def test_association_checks_and_filters_require_membership(data_fixture, settings):
    """Open policies still require membership, including across workspace lists."""
    from django.contrib.auth.models import AnonymousUser

    from baserow.core.handler import CoreHandler
    from baserow.core.integrations.models import Integration
    from baserow.core.integrations.operations import AssociateIntegrationOperationType

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    outsider = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    other = data_fixture.create_workspace(user=admin)
    shared = data_fixture.create_shared_application(workspace=workspace)
    allowed = data_fixture.create_smtp_integration(application=shared)
    restricted = data_fixture.create_smtp_integration(
        application=shared, usage_permissions=[person(admin)]
    )
    foreign = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=other)
    )
    handler = CoreHandler()
    operation = AssociateIntegrationOperationType.type
    local = Integration.objects.filter(application=shared)
    for actor in (outsider, AnonymousUser()):
        assert not association_allowed(allowed, actor)
        assert not handler.filter_queryset(actor, operation, local, workspace).exists()

    assert association_allowed(allowed, member)
    assert not association_allowed(restricted, member)
    assert not association_allowed(foreign, member)
    assert list(
        handler.filter_queryset(member, operation, local, workspace).values_list(
            "id", flat=True
        )
    ) == [allowed.id]
    visible = handler.filter_queryset_for_workspaces(
        member, operation, Integration.objects.all(), [workspace, other]
    )
    assert list(visible.values_list("id", flat=True)) == [allowed.id]

    settings.FEATURE_FLAGS = []
    assert association_allowed(restricted, member)
    assert not association_allowed(restricted, outsider)
    assert not handler.filter_queryset(member, operation, local).exists()


@pytest.mark.django_db
def test_association_operations_reject_foreign_workspace_contexts(data_fixture):
    """Even an admin of both workspaces must check the owning workspace."""
    from baserow.core.handler import CoreHandler
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.types import PermissionCheck

    actor = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=actor)
    other = data_fixture.create_workspace(user=actor)
    identity = data_fixture.create_identity(workspace=other)
    integration = data_fixture.create_smtp_integration(
        application=data_fixture.create_builder_application(workspace=other)
    )
    checks = [
        PermissionCheck(actor, "application.integration.associate", integration),
        PermissionCheck(
            actor, "identity.associate", IdentityHandler.get_workspace_user(identity)
        ),
    ]
    assert not any(
        CoreHandler().check_multiple_permissions(checks, workspace=workspace).values()
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "subjects", [None, [], [{"subject_type": "auth.User", "subject_id": 1}]]
)
@pytest.mark.parametrize("preloaded", [True, False])
def test_policy_cache_reuses_relation_loading(
    data_fixture, django_assert_num_queries, subjects, preloaded
):
    """Cached reads reuse joined policies, including absent and empty policies."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.models import IdentityUsagePermissions

    identity = data_fixture.create_identity()
    if subjects is not None:
        IdentityUsagePermissions.objects.create(identity=identity, subjects=subjects)
    queryset = type(identity).objects_and_identities.all()
    if preloaded:
        queryset = queryset.select_related("identity_usage_permissions")
    identity = queryset.get(pk=identity.pk)
    with local_cache.context():
        with django_assert_num_queries(0 if preloaded else 1):
            assert IdentityUsagePermissions.objects.get_for(
                identity, with_cache=True
            ) == (subjects or None)
        with django_assert_num_queries(0):
            assert IdentityUsagePermissions.objects.get_for(
                identity, with_cache=True
            ) == (subjects or None)
            assert IdentityUsagePermissions.objects.get_for(identity) == (
                subjects or None
            )


@pytest.mark.django_db
def test_policy_writes_update_the_loaded_relation(
    data_fixture, django_assert_num_queries
):
    """Writes replace an already loaded relation without requiring a refresh."""
    from baserow.core.cache import local_cache
    from baserow.core.identities.models import IdentityUsagePermissions

    identity = data_fixture.create_identity()
    manager = IdentityUsagePermissions.objects
    first = [{"subject_type": "auth.User", "subject_id": 1}]
    second = [{"subject_type": "auth.User", "subject_id": 2}]
    with local_cache.context():
        assert manager.get_for(identity, with_cache=True) is None
        for subjects in [first, second, None, first]:
            manager.set_for(identity, subjects)
            with django_assert_num_queries(0):
                assert manager.get_for(identity) == subjects
                assert manager.get_for(identity, with_cache=True) == subjects


@pytest.mark.django_db
def test_subject_batch_callback_preserves_partial_cache(
    data_fixture, django_assert_num_queries
):
    """One missing subject triggers one batch while existing cached objects survive."""
    from baserow.core.cache import local_cache
    from baserow.core.handler import CoreHandler

    users = [data_fixture.create_user() for _ in range(20)]
    references = [("auth.User", user.id) for user in users]
    with local_cache.context():
        with django_assert_num_queries(1):
            cached = CoreHandler().get_subjects(references[:1])
        with django_assert_num_queries(1):
            subjects = CoreHandler().get_subjects(references)
        assert subjects[references[0]] is cached[references[0]]
        assert subjects == dict(zip(references, users))
        with django_assert_num_queries(0):
            assert CoreHandler().get_subjects(references) == subjects


@pytest.mark.django_db
def test_serialization_refreshes_changed_integration_inputs(
    data_fixture, django_assert_num_queries
):
    """A policy or binding write on another instance must invalidate a warm read."""
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.cache import local_cache

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    shared = data_fixture.create_shared_application(workspace=workspace)
    restricted = data_fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(restricted, [person(admin)])
    integration = data_fixture.create_local_baserow_integration(
        application=shared, user=admin
    )
    denied = {"id": integration.id, "can_associate": False}

    with local_cache.context():
        snapshot = IntegrationService().get_integrations(member, shared)[0]
        with django_assert_num_queries(0):
            assert IntegrationSerializer(snapshot, context={"user": member}).data[
                "can_associate"
            ]

        IntegrationUsagePermissionsHandler.set(integration, [person(admin)])
        assert IntegrationSerializer(snapshot, context={"user": member}).data == denied
        assert IntegrationSerializer(snapshot).data == denied
        IntegrationUsagePermissionsHandler.set(integration, None)
        assert IntegrationService.can_associate(member, snapshot)

        integration.authorized_subject_id = restricted.id
        integration.save(update_fields=["authorized_subject_id"])
        assert IntegrationSerializer(snapshot, context={"user": member}).data == denied
        assert IntegrationService.can_associate(admin, snapshot)


@pytest.mark.django_db
def test_local_editors_keep_access_and_cannot_lock_themselves_out(
    api_client, data_fixture
):
    """Policies restrict ordinary editors without letting delegates grant themselves rights."""
    admin = data_fixture.create_user()
    editor, token = data_fixture.create_user_and_token()
    delegate, other_token = data_fixture.create_user_and_token()
    excluded = data_fixture.create_user()
    workspace = data_fixture.create_workspace(
        user=admin, members=[editor, delegate, excluded]
    )
    app = data_fixture.create_builder_application(workspace=workspace)
    item = data_fixture.create_smtp_integration(application=app)
    url = reverse("api:integrations:item", kwargs={"integration_id": item.id})
    subjects = reverse(
        "api:workspaces:usage_permissions_subjects",
        kwargs={"workspace_id": workspace.id},
    )
    auth = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    assert (
        api_client.get(subjects, {"application_id": app.id}, **auth).status_code == 200
    )
    assert (
        api_client.get(
            subjects,
            {"application_id": data_fixture.create_builder_application().id},
            **auth,
        ).status_code
        == 401
    )
    result = api_client.patch(
        url,
        {"usage_permissions": [person(delegate)], "edit_permissions": [person(editor)]},
        format="json",
        **auth,
    )
    assert result.status_code == 200, result.json()
    assert result.json()["can_edit"] and result.json()["can_associate"]
    assert result.json()["edit_permissions"][0]["subject_id"] == editor.id
    assert (
        api_client.get(subjects, {"integration_id": item.id}, **auth).status_code == 200
    )
    for actor, use, edit in [
        (editor, True, True),
        (admin, True, True),
        (delegate, True, False),
        (excluded, False, False),
    ]:
        assert association_allowed(item, actor) is use
        assert IntegrationService.can_edit(actor, item) is edit
    for values in [
        {"name": "New"},
        {"edit_permissions": None},
        {"usage_permissions": None},
    ]:
        assert (
            api_client.patch(
                url, values, format="json", HTTP_AUTHORIZATION=f"JWT {other_token}"
            ).status_code
            == 401
        )
    assert (
        api_client.get(
            subjects,
            {"integration_id": item.id},
            HTTP_AUTHORIZATION=f"JWT {other_token}",
        ).status_code
        == 401
    )
    with pytest.raises(PermissionException):
        IntegrationService().delete_integration(delegate, item)
    with pytest.raises(PermissionException):
        IntegrationService().move_integration(delegate, item)
    result = api_client.patch(
        url,
        {"edit_permissions": [person(delegate)], "usage_permissions": None},
        format="json",
        **auth,
    )
    assert result.status_code == 400
    assert result.json()["error"] == "ERROR_INTEGRATION_EDITOR_SELF_EXCLUSION"
    item.refresh_from_db()
    assert item.edit_permissions == [person(editor)]
    assert item.usage_permissions == [person(delegate)]
    result = api_client.patch(url, {"edit_permissions": []}, format="json", **auth)
    assert result.status_code == 200
    assert result.json()["edit_permissions"] is None
    assert association_allowed(item, excluded)


@pytest.mark.django_db
def test_local_policy_creation_and_admin_override(data_fixture):
    """An admin may name other editors and still manage a restricted integration."""
    from baserow.core.integrations.exceptions import IntegrationEditorSelfExclusion

    admin = data_fixture.create_user()
    editor = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[editor])
    app = data_fixture.create_builder_application(workspace=workspace)
    service = IntegrationService()
    integration_type = integration_type_registry.get("local_baserow")
    with pytest.raises(IntegrationEditorSelfExclusion):
        service.create_integration(
            editor,
            integration_type,
            app,
            name="Invalid",
            edit_permissions=[person(admin)],
        )
    assert not app.integrations.exists()
    item = service.create_integration(
        admin,
        integration_type,
        app,
        name="Valid",
        edit_permissions=[person(editor)],
        usage_permissions=[person(editor)],
    )
    assert service.can_edit(admin, item)
    assert association_allowed(item, admin)
    service.update_integration(admin, item, edit_permissions=[person(admin)])
    assert not service.can_edit(editor, item)
    assert association_allowed(item, editor)


@pytest.mark.django_db
def test_local_edit_permissions_are_batched(data_fixture, django_assert_num_queries):
    """Both policies and effective rights must already be loaded for a list."""
    from baserow.api.integrations.serializers import PolymorphicIntegrationSerializer
    from baserow.core.cache import local_cache

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    app = data_fixture.create_builder_application(workspace=workspace)
    for _ in range(10):
        data_fixture.create_smtp_integration(
            application=app,
            usage_permissions=[person(admin)],
            edit_permissions=[person(member)],
        )
    with local_cache.context():
        items = IntegrationService().get_integrations(member, app)
        with django_assert_num_queries(0):
            payload = PolymorphicIntegrationSerializer(
                items, many=True, context={"user": member}
            ).data
        assert len(payload) == 10
        assert all(item["can_edit"] and item["can_associate"] for item in payload)


@pytest.mark.django_db
def test_restoring_an_integration_requires_edit_access(data_fixture):
    """Trashing an integration must not discard its edit policy."""
    from baserow.core.trash.handler import TrashHandler

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    app = data_fixture.create_builder_application(workspace=workspace)
    item = data_fixture.create_smtp_integration(
        application=app, edit_permissions=[person(admin)]
    )
    IntegrationService().delete_integration(admin, item)
    with pytest.raises(PermissionException):
        TrashHandler.restore_item(member, "integration", item.id)
    TrashHandler.restore_item(admin, "integration", item.id)
    assert not IntegrationService.can_edit(member, item)
