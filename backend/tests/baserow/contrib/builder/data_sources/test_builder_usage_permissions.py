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
        columns=[("Name", {"type": "text", "primary": True})],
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
def test_revoked_identity_association_does_not_block_existing_draft_data(
    delegated_source, data_fixture, mode
):
    """Revoking new associations must preserve reads from configured sources."""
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
    if mode == "simulate":
        DataSourceService().simulate_dispatch_data_source(member, source, context)
        result = source.service.sample_data
    elif mode == "record_names":
        source.service = data_fixture.create_local_baserow_list_rows_service(
            integration=source.service.integration, table=source.service.specific.table
        )
        source.save()
        result = DataSourceService().handler.get_record_names(source, [1], context)
    else:
        result = DataSourceService().dispatch_data_source(member, source, context)
    assert "Secret canary" in str(result)


@pytest.mark.django_db
def test_workspace_integration_policy_preserves_existing_draft_dispatch(
    delegated_source, data_fixture
):
    """Workspace delegation restricts new associations, not configured source reads."""
    admin, member, _, source = delegated_source
    integration = source.service.integration
    integration.application = data_fixture.create_shared_application(
        workspace=source.page.builder.workspace
    )
    integration.save()
    IntegrationUsagePermissionsHandler.set(
        integration, [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    result = DataSourceService().dispatch_data_source(
        member, source, context_for(member, source.page)
    )
    assert "Secret canary" in str(result)


@pytest.mark.django_db
def test_nested_draft_source_retains_access_after_association_revocation(
    delegated_source, data_fixture
):
    """Nested references retain the authority of their configured integrations."""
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
    result = DataSourceService().dispatch_data_source(
        member, dependent, context_for(member, source.page)
    )
    assert "Secret canary" in str(result)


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
def test_saved_samples_remain_visible_in_source_list(
    delegated_source, api_client, data_fixture, granted, policy_scope
):
    """Changing association rights must preserve saved samples and their schema."""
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
    assert "Secret canary" in str(response.data)
    assert response.data[0]["sample_data"] is not None
    assert response.data[0]["schema"] is not None


@pytest.mark.django_db
@pytest.mark.parametrize("event_type", ["data_source_created", "data_source_updated"])
def test_source_broadcast_preserves_samples_after_association_revocation(
    delegated_source, event_type, django_capture_on_commit_callbacks
):
    from baserow.contrib.builder.ws.data_sources import signals

    admin, member, identity, source = delegated_source
    DataSourceService().simulate_dispatch_data_source(
        admin, source, context_for(admin, source.page)
    )
    IdentityService().update_identity(
        admin,
        identity,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
    )
    with (
        patch(
            "baserow.contrib.builder.ws.data_sources.signals.broadcast_to_permitted_users"
        ) as broadcast,
        django_capture_on_commit_callbacks(execute=True),
    ):
        getattr(signals, event_type)(sender=None, data_source=source, user=member)
    broadcast.delay.assert_called_once()
    payload = broadcast.delay.call_args.args[4]
    assert payload["type"] == event_type
    assert payload["data_source"]["id"] == source.id
    assert "Secret canary" in str(payload["data_source"]["sample_data"])


@pytest.mark.django_db
@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("policy_scope", ["identity", "workspace_integration"])
def test_source_schema_and_options_remain_visible_after_revocation(
    delegated_source, data_fixture, api_client, preview, policy_scope
):
    """Editor and preview expose the configured source regardless of association grants."""
    from baserow.contrib.builder.preview import (
        BuilderPreviewGrantHandler,
        get_builder_preview_cookie_name,
    )

    admin, member, identity, source = delegated_source
    table = source.service.specific.table
    field = data_fixture.create_single_select_field(table=table, name="Choices")
    data_fixture.create_select_option(field=field, value="Option canary", color="red")
    for field_id in (table.field_set.get(name="Name").id, field.id):
        data_fixture.create_builder_heading_element(
            page=source.page, value=f"get('data_source.{source.id}.field_{field_id}')"
        )
    if preview:
        token = BuilderPreviewGrantHandler().create_grant(source.page.builder, member)
        _, session = BuilderPreviewGrantHandler().exchange_token(token)
        api_client.cookies[get_builder_preview_cookie_name()] = session
        route = "api:builder:preview:list_data_sources"
    else:
        api_client.force_authenticate(user=member)
        route = "api:builder:data_source:list"
    route_kwargs = {"page_id": source.page_id}
    if preview:
        route_kwargs["builder_id"] = source.page.builder_id
    url = reverse(route, kwargs=route_kwargs)
    before = api_client.get(url)
    assert before.status_code == 200, before.data
    assert "Option canary" in str(before.data)
    assert "Name" in str(before.data)
    policy = [{"subject_type": "auth.User", "subject_id": admin.id}]
    if policy_scope == "identity":
        IdentityService().update_identity(admin, identity, usage_permissions=policy)
    else:
        integration = source.service.integration
        integration.application = data_fixture.create_shared_application(
            workspace=source.page.builder.workspace
        )
        integration.save()
        IntegrationUsagePermissionsHandler.set(integration, policy)
    after = api_client.get(url)
    assert after.status_code == 200
    assert after.data == before.data


@pytest.mark.django_db
@pytest.mark.parametrize("include_integration", [False, True])
def test_source_edits_retain_existing_integration_after_revocation(
    delegated_source, api_client, include_integration
):
    """Editing a configured source does not require permission to associate it again."""
    admin, member, identity, source = delegated_source
    IdentityService().update_identity(
        admin,
        identity,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
    )
    api_client.force_authenticate(user=member)
    values = {"name": "Renamed source"}
    if include_integration:
        values["integration_id"] = source.service.integration_id
    response = api_client.patch(
        reverse("api:builder:data_source:item", kwargs={"data_source_id": source.id}),
        values,
        format="json",
    )
    assert response.status_code == 200, response.data
    source.refresh_from_db()
    assert source.name == "Renamed source"
    assert source.service.integration_id is not None
