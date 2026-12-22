from django.urls import reverse

import pytest
from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowListRowsUserServiceType,
)
from baserow.core.exceptions import PermissionException
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)
from baserow.core.usage_permissions.handler import UsagePermissions


def association_allowed(instance, user):
    """Check the registered association operation with the current membership."""
    from baserow.core.handler import CoreHandler

    workspace = instance.application.workspace
    if workspace is None:
        return True
    return CoreHandler().check_permissions(
        user,
        "application.integration.associate",
        workspace=workspace,
        context=instance,
        raise_permission_exceptions=False,
    )


def person(user):
    return {"subject_type": "auth.User", "subject_id": user.id}


@pytest.mark.django_db
@pytest.mark.parametrize("allowed", [True, False])
def test_workspace_integration_association_policy(data_fixture, allowed):
    """Use the same eligibility for selection, defaults and direct ID submissions."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    shared = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=shared,
        authorized_identity=identity,
        usage_permissions=[person(member)] if allowed else [person(admin)],
    )
    service = IntegrationService()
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
def test_only_admins_can_change_usage_permissions(api_client, data_fixture):
    """A workspace member cannot clear a shared integration's policy."""
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    instance = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    url = reverse("api:integrations:item", kwargs={"integration_id": instance.id})
    response = api_client.patch(
        url, {"usage_permissions": []}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == 401
    instance.refresh_from_db()
    assert (instance.usage_permissions) is None


@pytest.mark.django_db
def test_admin_api_stores_and_clears_usage_permissions(api_client, data_fixture):
    """An admin can restrict a shared integration and then reopen access."""
    admin, token = data_fixture.create_user_and_token()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    instance = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    url = reverse("api:integrations:item", kwargs={"integration_id": instance.id})
    from baserow.core.integrations.models import IntegrationUsagePermissions

    policy_model = IntegrationUsagePermissions
    owner = {"integration": instance}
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
    assert (instance.usage_permissions) == [person(member)]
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
def test_realtime_payload_omits_restricted_integration_details(data_fixture, mocker):
    """A broadcast shared by multiple actors cannot expose restricted integration details."""
    mock_broadcast_to_users = mocker.patch("baserow.ws.tasks.broadcast_to_users")
    from baserow.core.integrations.tasks import (
        broadcast_to_workspace_integration_users,
    )

    admin = data_fixture.create_user()
    allowed = data_fixture.create_user()
    denied = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[allowed, denied])
    application = data_fixture.create_shared_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=admin, usage_permissions=[person(allowed)]
    )
    from baserow.api.integrations.serializers import IntegrationSerializer

    payload = {
        "type": "integration_updated",
        "integration": integration_type_registry.get_serializer(
            integration, IntegrationSerializer
        ).data,
    }
    data_fixture.create_builder_application(workspace=workspace)
    broadcast_to_workspace_integration_users(
        workspace.id, payload, integration_type="local_baserow"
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
def test_owner_creation_rolls_back_if_dedicated_policy_cannot_be_saved(
    data_fixture, mocker
):
    """A failed policy write must never leave a new default-open owner behind."""
    from baserow.core.integrations.handler import IntegrationHandler
    from baserow.core.integrations.models import Integration

    workspace = data_fixture.create_workspace()
    application = data_fixture.create_shared_application(workspace=workspace)
    model = Integration.objects
    before = model.count()
    policy_handler = IntegrationUsagePermissionsHandler
    mocker.patch.object(
        policy_handler,
        "set",
        side_effect=RuntimeError("Policy write failed"),
    )
    with pytest.raises(RuntimeError, match="Policy write failed"):
        IntegrationHandler().create_integration(
            integration_type_registry.get("local_baserow"),
            application,
            name="Must roll back",
            usage_permissions=[],
        )
    assert model.count() == before


@pytest.mark.django_db
def test_shared_policy_manager_invalidates_cached_owner_configuration(data_fixture):
    """Reusing an owner must reflect policy creation, replacement and removal."""
    from baserow.core.integrations.models import IntegrationUsagePermissions

    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(members=[member])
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
def test_selector_minimizes_forbidden_references_and_preserves_management(
    api_client, data_fixture
):
    """Forbidden entries expose only IDs; administrators retain complete details."""
    admin, admin_token = data_fixture.create_user_and_token()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    owner = data_fixture.create_shared_application(workspace=workspace)
    identity = data_fixture.create_identity(
        workspace=workspace, name="Private identity canary"
    )
    used = data_fixture.create_local_baserow_integration(
        application=owner,
        authorized_identity=identity,
        usage_permissions=[person(admin)],
        name="Private used canary",
    )
    unused = data_fixture.create_local_baserow_integration(
        application=owner,
        authorized_identity=identity,
        usage_permissions=[person(admin)],
        name="Private unused canary",
    )
    service = data_fixture.create_local_baserow_list_rows_service(integration=used)
    data_fixture.create_builder_data_source(builder=builder, service=service)
    url = f"/api/application/{builder.id}/workspace-integrations/"
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == 200
    choices = response.json()["integrations"]
    assert choices == [
        {"id": used.id, "can_associate": False},
        {"id": unused.id, "can_associate": False},
    ]
    assert "canary" not in str(choices)
    response = api_client.get(
        f"/api/application/{owner.id}/integrations/",
        HTTP_AUTHORIZATION=f"JWT {admin_token}",
    )
    assert response.status_code == 200
    assert {item["name"] for item in response.json()} == {used.name, unused.name}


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
    """Policy and actor-role reads stay fixed for distinct subjects."""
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
    shared = data_fixture.create_shared_application(workspace=workspace)
    for _ in range(count):
        identity = data_fixture.create_identity(workspace=workspace)
        data_fixture.create_local_baserow_integration(
            application=shared,
            authorized_identity=identity,
            usage_permissions=[person(member)],
        )
    integrations = list(IntegrationHandler().get_integrations(application=shared))

    with local_cache.context():
        with django_assert_max_num_queries(14):
            response_instances = IntegrationService().get_integrations(member, shared)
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
            response_instances = IntegrationService().get_integrations(excluded, shared)
            context = {"user": excluded}
        with django_assert_num_queries(0):
            denied = AuthorizationSerializer(
                response_instances, many=True, context=context
            ).data
    assert denied == [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("cache_enabled", [True, False])
def test_integration_list_permissions_remain_fresh_between_requests(
    api_client, data_fixture, settings, cache_enabled
):
    """Preloaded integration policies must be reread by the next list request."""
    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    builder = data_fixture.create_builder_application(workspace=workspace)
    owner = data_fixture.create_shared_application(workspace=workspace)
    identities = [data_fixture.create_identity(workspace=workspace) for _ in range(2)]
    integrations = []
    for identity in identities:
        integrations.append(
            data_fixture.create_local_baserow_integration(
                application=owner,
                authorized_identity=identity,
                usage_permissions=[person(admin)],
            )
        )
    url = f"/api/application/{builder.id}/workspace-integrations/"

    def list_integrations():
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
        assert response.status_code == 200
        return response.json()["integrations"]

    expected_denied = [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]
    assert list_integrations() == expected_denied
    for integration in integrations:
        IntegrationUsagePermissionsHandler.set(integration, [person(member)])
    allowed = list_integrations()
    assert all(entry["can_associate"] for entry in allowed)
    assert [entry["authorized_subject"]["id"] for entry in allowed] == [
        identity.id for identity in identities
    ]
    for integration in integrations:
        IntegrationUsagePermissionsHandler.set(integration, [person(admin)])
    assert list_integrations() == expected_denied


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
def test_response_snapshots_do_not_contaminate_sources_or_other_actors(data_fixture):
    """Two viewers can serialize the same integration without sharing decisions."""
    from baserow.api.integrations.serializers import (
        PolymorphicIntegrationSerializer,
    )
    from baserow.core.cache import local_cache

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    shared = data_fixture.create_shared_application(workspace=workspace)
    identity = data_fixture.create_identity(
        workspace=workspace, name="Private identity"
    )
    integration = data_fixture.create_local_baserow_integration(
        application=shared,
        authorized_identity=identity,
        usage_permissions=[person(admin)],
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
@pytest.mark.parametrize("stale_kind", ["former_member", "deleted_user"])
def test_updates_retain_stale_delegates_but_reject_new_invalid_references(
    api_client, data_fixture, stale_kind
):
    """Round-tripped restrictions survive stale delegates until explicitly removed."""
    from baserow.core.models import WorkspaceUser

    admin, token = data_fixture.create_user_and_token()
    former = data_fixture.create_user()
    observer = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[former, observer])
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
def test_handlers_preload_policy_subjects_for_serialization(
    data_fixture, django_assert_num_queries, mocker
):
    """Names use preloaded subjects without extra queries or changes to stored policies."""
    from baserow.api.integrations.serializers import IntegrationSerializer

    admin = data_fixture.create_user()
    delegate = data_fixture.create_user(first_name="Delegate")
    workspace = data_fixture.create_workspace(user=admin, members=[delegate])
    owner = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )
    handler = IntegrationUsagePermissionsHandler
    serializer = IntegrationSerializer
    policy = [person(delegate)]
    handler.set(owner, policy)
    check = mocker.spy(IntegrationService, "get_association_permissions")
    response = IntegrationService().get_integration(admin, owner.id)
    check.assert_not_called()
    context = {"user": admin}
    expected = [{**person(delegate), "subject_name": "Delegate"}]
    output = serializer(response, context=context)
    with django_assert_num_queries(0):
        field = output.fields["usage_permissions"]
        assert field.to_representation(response.usage_permissions) == expected
    assert output.data["usage_permissions"] == expected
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
@pytest.mark.parametrize("cache_enabled", [False, True])
def test_association_operations_batch_mixed_actors_without_cache_n_plus_one(
    data_fixture, settings, cache_enabled
):
    """The registered chain keeps SQL fixed for one or twenty workspace integrations."""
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
    application = data_fixture.create_shared_application(workspace=workspace)
    integrations = []
    for _ in range(20):
        integrations.append(
            data_fixture.create_local_baserow_integration(
                application=application, user=admin, usage_permissions=[person(allowed)]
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
    from baserow.core.types import PermissionCheck

    actor = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=actor)
    other = data_fixture.create_workspace(user=actor)
    integration = data_fixture.create_smtp_integration(
        application=data_fixture.create_builder_application(workspace=other)
    )
    checks = [
        PermissionCheck(actor, "application.integration.associate", integration),
    ]
    assert not any(
        CoreHandler().check_multiple_permissions(checks, workspace=workspace).values()
    )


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
    """A policy write on another instance must invalidate a warm read."""
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.cache import local_cache

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    shared = data_fixture.create_shared_application(workspace=workspace)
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
