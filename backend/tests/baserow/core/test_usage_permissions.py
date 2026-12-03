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
    assert [
        i.id for i in service.get_workspace_integrations(member, application)[2]
    ] == ([integration.id] if allowed else [])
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
    # Admins can still manage resources they haven't been delegated to use.
    assert [i.id for i in service.get_integrations(admin, shared)] == [integration.id]


@pytest.mark.django_db
def test_restricting_an_identity_guards_edits_retaining_an_integration(data_fixture):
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
    with pytest.raises(PermissionException):
        LocalBaserowListRowsUserServiceType().prepare_values(
            {}, member, instance=service
        )
    assert IntegrationService().get_integrations(member, integration.application) == []


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_only_admins_can_change_usage_permissions(api_client, data_fixture, resource):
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
    assert UsagePermissions.allows([], member, workspace)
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
    assert not UsagePermissions.allows([person(outsider)], outsider, workspace)


@pytest.mark.django_db
def test_subject_options_are_admin_only_paginated_and_workspace_scoped(
    api_client, data_fixture
):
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
    with pytest.raises(PermissionException):
        service.update_configuration(member, agent.id, instructions="New instructions")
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
def test_realtime_metadata_is_not_sent_to_users_without_usage_permissions(
    data_fixture, mocker, shared
):
    """Realtime updates must not reintroduce filtered choices or their metadata."""
    mock_broadcast_to_users = mocker.patch("baserow.ws.tasks.broadcast_to_users")
    from baserow.core.integrations.tasks import (
        broadcast_to_application_integration_users,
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
        broadcast_to_application_integration_users(
            workspace.id, integration.id, payload
        )
    delivered = {
        user_id: call.args[1]
        for call in mock_broadcast_to_users.call_args_list
        for user_id in call.args[0]
    }
    assert delivered[allowed.id] == payload
    assert delivered[admin.id] == payload
    assert delivered[denied.id] == {
        "type": "integration_deleted",
        "integration_id": integration.id,
        "application_id": application.id,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("grant", ["denied", "selected", "everyone"])
def test_renaming_integration_checks_retained_identity_access(
    api_client, data_fixture, grant
):
    """An ordinary edit must not return metadata under an unauthorized identity."""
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
    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        {"name": "Renamed integration"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    integration.refresh_from_db()
    assert integration.authorized_subject_id == identity.id
    if grant == "denied":
        assert response.status_code == 401
        assert integration.name == "Original name"
        assert database.name not in str(response.data)
        assert "context_data" not in response.data
        assert "authorized_subject" not in response.data
    else:
        assert response.status_code == 200
        assert integration.name == "Renamed integration"
        assert response.data["authorized_subject"]["id"] == identity.id
        assert database.name in str(response.data["context_data"])


@pytest.mark.django_db
@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("transition", ["rebind", "rebind_open", "revoke"])
def test_queued_integration_metadata_uses_current_authorization(
    data_fixture, mocker, shared, transition
):
    """A queued snapshot cannot borrow a replacement identity's usage grant."""
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.integrations.tasks import (
        broadcast_to_application_integration_users,
        broadcast_to_workspace_integration_users,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    application = (
        data_fixture.create_shared_application(workspace=workspace)
        if shared
        else builder
    )
    database = data_fixture.create_database_application(
        workspace=workspace, name="Queued private database canary"
    )
    data_fixture.create_database_table(database=database)
    old_identity = data_fixture.create_identity(workspace=workspace, role_uid="ADMIN")
    old_policy = [person(member)] if transition == "revoke" else [person(admin)]
    IdentityService().update_identity(admin, old_identity, usage_permissions=old_policy)
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=old_identity
    )
    payload = {
        "type": "integration_updated",
        "integration": integration_type_registry.get_serializer(
            integration, IntegrationSerializer
        ).data,
    }
    assert payload["integration"]["authorized_subject"]["id"] == old_identity.id
    assert database.name in str(payload["integration"]["context_data"])
    database.name = "Current database metadata"
    database.save()
    if transition == "revoke":
        IdentityService().update_identity(
            admin, old_identity, usage_permissions=[person(admin)]
        )
        current_identity = old_identity
    else:
        current_identity = data_fixture.create_identity(
            workspace=workspace, role_uid="ADMIN"
        )
        IdentityService().update_identity(
            admin,
            current_identity,
            usage_permissions=None if transition == "rebind_open" else [person(member)],
        )
        integration.authorized_subject_id = current_identity.id
        integration.save()
    broadcast = mocker.patch("baserow.ws.tasks.broadcast_to_users")
    if shared:
        broadcast_to_workspace_integration_users.apply(
            args=(workspace.id, payload, "origin"),
            kwargs={"integration_type": "local_baserow"},
            throw=True,
        ).get()
    else:
        broadcast_to_application_integration_users.apply(
            args=(workspace.id, integration.id, payload, "origin"),
            throw=True,
        ).get()
    delivered = {
        user_id: call.args[1]
        for call in broadcast.call_args_list
        for user_id in call.args[0]
    }
    if transition == "revoke":
        assert delivered[member.id] == {
            "type": "integration_deleted",
            "integration_id": integration.id,
            "application_id": application.id,
        }
    else:
        assert (
            delivered[member.id]["integration"]["authorized_subject"]["id"]
            == current_identity.id
        )
        assert delivered[member.id] != payload
        assert "Queued private database canary" not in str(delivered[member.id])
        assert database.name in str(delivered[member.id]["integration"]["context_data"])
    assert all(
        call.kwargs["ignore_web_socket_id"] == "origin"
        for call in broadcast.call_args_list
    )


@pytest.mark.django_db
@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("change", ["deleted", "moved"])
def test_queued_integration_metadata_is_dropped_after_scope_changes(
    data_fixture, mocker, shared, change
):
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.integrations.tasks import (
        broadcast_to_application_integration_users,
        broadcast_to_workspace_integration_users,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    application = (
        data_fixture.create_shared_application(workspace=workspace)
        if shared
        else builder
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user
    )
    integration_id = integration.id
    payload = {
        "type": "integration_updated",
        "integration": integration_type_registry.get_serializer(
            integration, IntegrationSerializer
        ).data,
    }
    if change == "deleted":
        integration.delete()
    else:
        integration.application = data_fixture.create_builder_application(
            workspace=workspace
        )
        integration.save()
    broadcast = mocker.patch("baserow.ws.tasks.broadcast_to_users")
    if shared:
        broadcast_to_workspace_integration_users.apply(
            args=(workspace.id, payload), throw=True
        ).get()
    else:
        broadcast_to_application_integration_users.apply(
            args=(workspace.id, integration_id, payload), throw=True
        ).get()
    broadcast.assert_not_called()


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
    from baserow.core.identities.models import IdentityUsagePermissions
    from baserow.core.integrations.models import IntegrationUsagePermissions

    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=member)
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
    assert not UsagePermissions.allows(policy_handler.get(owner), member, workspace)
    policy_handler.set(owner, [person(member)])
    assert policy_handler.get(owner) == [person(member)]
    assert UsagePermissions.allows(policy_handler.get(owner), member, workspace)
    policy_handler.set(owner, [])
    assert policy_handler.get(owner) is None
    assert UsagePermissions.allows(policy_handler.get(owner), member, workspace)
    assert not model.objects.exists()
