from unittest.mock import patch

from django.http import HttpRequest
from django.urls import reverse

import pytest

from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.data_sources.models import DataSource
from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.core.exceptions import PermissionException
from baserow.core.identities.service import IdentityService
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)


@pytest.fixture
def delegated_source(data_fixture):
    """A draft source backed by a privileged identity and a private canary row."""
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    identity = data_fixture.create_identity(workspace=workspace, role_uid="ADMIN")
    database = data_fixture.create_database_application(workspace=workspace)
    table, fields, rows = data_fixture.build_table(
        database=database,
        user=admin,
        columns=[("Name", "text")],
        rows=[["Secret canary"]],
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, authorized_identity=identity
    )
    service = data_fixture.create_local_baserow_get_row_service(
        integration=integration, table=table, row_id=str(rows[0].id)
    )
    source = data_fixture.create_builder_data_source(page=page, service=service)
    return admin, member, identity, source


def context_for(member, page, **kwargs):
    request = HttpRequest()
    request.user = member
    return BuilderDispatchContext(
        request, page, only_expose_public_allowed_properties=False, **kwargs
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode", ["dispatch", "simulate", "sample", "cached", "record_names"]
)
def test_revoked_identity_cannot_supply_draft_data(delegated_source, mode):
    """Revocation must cover previews, test runs, caches and record-name lookups."""
    admin, member, identity, source = delegated_source
    IdentityService().update_identity(
        admin,
        identity,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
    )
    context = context_for(member, source.page, use_sample_data=mode == "sample")
    if mode == "sample":
        source.service.sample_data = {"data": {"Name": "Secret canary"}}
        source.service.save()
    if mode == "cached":
        context.cache["data_source_contents"] = {source.id: {"Name": "Secret canary"}}
    with pytest.raises(PermissionException):
        if mode == "simulate":
            DataSourceService().simulate_dispatch_data_source(member, source, context)
        elif mode == "record_names":
            DataSourceService().handler.get_record_names(source, [1], context)
        else:
            DataSourceService().dispatch_data_source(member, source, context)


@pytest.mark.django_db
def test_workspace_integration_policy_also_guards_draft_dispatch(
    delegated_source, data_fixture
):
    """An open identity cannot bypass a restricted workspace integration policy."""
    admin, member, _, source = delegated_source
    integration = source.service.integration
    integration.application = data_fixture.create_shared_application(
        workspace=source.page.builder.workspace
    )
    integration.save()
    IntegrationUsagePermissionsHandler.set(
        integration, [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    with pytest.raises(PermissionException):
        DataSourceService().dispatch_data_source(
            member, source, context_for(member, source.page)
        )


@pytest.mark.django_db
def test_nested_draft_source_cannot_read_a_revoked_identity(
    delegated_source, data_fixture
):
    """An allowed source must not bypass revocation through a formula reference."""
    admin, member, identity, source = delegated_source
    integration = data_fixture.create_local_baserow_integration(
        application=source.page.builder, authorized_user=member
    )
    dependent = data_fixture.create_builder_local_baserow_get_row_data_source(
        page=source.page,
        integration=integration,
        table=source.service.specific.table,
        row_id=f"get('data_source.{source.id}.id')",
    )
    IdentityService().update_identity(
        admin,
        identity,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
    )
    with pytest.raises(PermissionException):
        DataSourceService().dispatch_data_source(
            member, dependent, context_for(member, source.page)
        )


@pytest.mark.django_db
@pytest.mark.parametrize("published", [False, True])
def test_draft_grant_and_published_execution_keep_working(
    delegated_source, data_fixture, published
):
    """Explicit draft grants work; published copies keep their runtime authority."""
    admin, member, identity, source = delegated_source
    if published:
        domain = data_fixture.create_builder_custom_domain(builder=source.page.builder)
        domain = DomainHandler().publish(domain)
        source = DataSource.objects.get(page__builder=domain.published_to)
        policy = [{"subject_type": "auth.User", "subject_id": admin.id}]
    else:
        policy = [{"subject_type": "auth.User", "subject_id": member.id}]
    IdentityService().update_identity(admin, identity, usage_permissions=policy)
    result = DataSourceService().dispatch_data_source(
        member, source, context_for(member, source.page)
    )
    assert "Secret canary" in str(result)


@pytest.mark.django_db
@pytest.mark.parametrize("granted", [False, True])
@pytest.mark.parametrize("policy_scope", ["identity", "workspace_integration"])
def test_saved_samples_are_filtered_in_source_list(
    delegated_source, api_client, data_fixture, granted, policy_scope
):
    admin, member, identity, source = delegated_source
    # Save a real privileged result before applying the viewer's policy.
    DataSourceService().simulate_dispatch_data_source(
        admin, source, context_for(admin, source.page)
    )
    policy = (
        [{"subject_type": "auth.User", "subject_id": member.id}]
        if granted
        else [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    if policy_scope == "identity":
        IdentityService().update_identity(admin, identity, usage_permissions=policy)
    else:
        integration = source.service.integration
        integration.application = data_fixture.create_shared_application(
            workspace=source.page.builder.workspace
        )
        integration.save()
        IntegrationUsagePermissionsHandler.set(integration, policy)
    api_client.force_authenticate(user=member)
    response = api_client.get(
        reverse("api:builder:data_source:list", kwargs={"page_id": source.page_id})
    )
    assert response.status_code == 200
    assert response.data[0]["id"] == source.id
    assert ("Secret canary" in str(response.data)) is granted
    if not granted:
        assert response.data[0]["sample_data"] is None
        assert response.data[0]["schema"] is None
        assert response.data[0]["context_data"] == {}
        assert response.data[0]["context_data_schema"] is None


@pytest.mark.django_db
@pytest.mark.parametrize("event_type", ["data_source_created", "data_source_updated"])
def test_saved_samples_are_filtered_for_each_broadcast_recipient(
    delegated_source, data_fixture, event_type
):
    from baserow.contrib.builder.ws.data_sources.tasks import (
        broadcast_data_source_to_permitted_users,
    )

    admin, member, identity, source = delegated_source
    allowed = data_fixture.create_user()
    data_fixture.create_user_workspace(
        workspace=source.page.builder.workspace, user=allowed
    )
    DataSourceService().simulate_dispatch_data_source(
        admin, source, context_for(admin, source.page)
    )
    # Grants can change after an event was queued; render with current permissions.
    IdentityService().update_identity(
        admin,
        identity,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": allowed.id}],
    )
    with patch("baserow.ws.tasks.broadcast_to_users_individual_payloads") as broadcast:
        broadcast_data_source_to_permitted_users.apply(
            args=(source.id, event_type, "origin"), throw=True
        ).get()
    payloads = broadcast.call_args.args[0]
    assert "Secret canary" in str(payloads[str(allowed.id)])
    assert "Secret canary" not in str(payloads[str(member.id)])
    assert payloads[str(member.id)]["data_source"]["id"] == source.id
    assert payloads[str(member.id)]["data_source"]["sample_data"] is None
    assert payloads[str(member.id)]["data_source"]["context_data"] == {}
    assert broadcast.call_args.kwargs["ignore_web_socket_id"] == "origin"
