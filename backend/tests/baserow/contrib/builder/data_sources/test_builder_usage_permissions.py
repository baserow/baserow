from django.http import HttpRequest
from django.urls import reverse

import pytest

from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.data_sources.service import DataSourceService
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
@pytest.mark.parametrize("granted", [False, True])
def test_saved_samples_remain_visible_in_source_list(
    delegated_source, api_client, data_fixture, granted
):
    """Changing association rights must preserve saved samples and their schema."""
    admin, member, _, source = delegated_source
    # Save a real privileged result before applying the viewer's policy.
    DataSourceService().simulate_dispatch_data_source(
        admin, source, context_for(admin, source.page)
    )
    policy = (
        [{"subject_type": "auth.User", "subject_id": member.id}]
        if granted
        else [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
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
@pytest.mark.parametrize("preview", [False, True])
def test_source_schema_and_options_remain_visible_after_revocation(
    delegated_source, data_fixture, api_client, preview
):
    """Editor and preview expose the configured source regardless of association grants."""
    from baserow.contrib.builder.preview import (
        BuilderPreviewGrantHandler,
        get_builder_preview_cookie_name,
    )

    admin, member, _, source = delegated_source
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
    integration = source.service.integration
    integration.application = data_fixture.create_shared_application(
        workspace=source.page.builder.workspace
    )
    integration.save()
    IntegrationUsagePermissionsHandler.set(integration, policy)
    after = api_client.get(url)
    assert after.status_code == 200
    assert after.data == before.data
