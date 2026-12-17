from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from rest_framework import serializers
from rest_framework.status import HTTP_200_OK
from tqdm import tqdm

from baserow.contrib.integrations.local_baserow.integration_types import (
    LocalBaserowIntegrationType,
)
from baserow.core.admin.users.handler import UserAdminHandler
from baserow.core.cache import local_cache
from baserow.core.handler import CoreHandler
from baserow.core.integrations.exceptions import IntegrationImproperlyConfigured
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.snapshots.handler import SnapshotHandler
from baserow.core.utils import Progress


@pytest.mark.django_db
def test_create_local_baserow_integration_with_user(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = integration_type_registry.get("local_baserow")

    integration = IntegrationService().create_integration(
        user, integration_type, application=application
    )

    assert integration.authorized_subject == user
    assert integration.authorized_subject_type == "auth.User"
    assert integration.authorized_subject_id == user.id


@pytest.mark.django_db
def test_authorized_subject_is_locally_cached(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user
    )

    with local_cache.context(), CaptureQueriesContext(connection) as queries:
        assert integration.authorized_subject == user
        assert integration.authorized_subject == user

    assert len(queries) == 1


@pytest.mark.django_db
def test_update_local_baserow_integration_authorizes_current_user_only(data_fixture):
    user = data_fixture.create_user()
    other_user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    identity = data_fixture.create_identity(
        workspace=application.workspace, name="Writer", role_uid="ADMIN"
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )

    updated_integration = (
        IntegrationService()
        .update_integration(
            user,
            integration,
            authorized_subject_type="auth.User",
            authorized_subject_id=user.id,
        )
        .integration
    )

    assert updated_integration.authorized_subject == user

    with pytest.raises(serializers.ValidationError):
        IntegrationService().update_integration(
            user,
            updated_integration,
            authorized_subject_type="auth.User",
            authorized_subject_id=other_user.id,
        )


@pytest.mark.django_db
def test_update_local_baserow_integration_keeps_existing_authorization(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    identity = data_fixture.create_identity(
        workspace=application.workspace, name="Writer", role_uid="ADMIN"
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )

    updated_integration = (
        IntegrationService()
        .update_integration(user, integration, name="Renamed integration")
        .integration
    )

    assert updated_integration.name == "Renamed integration"
    assert updated_integration.authorized_subject == identity


@pytest.mark.django_db
def test_workspace_members_bind_an_integration_to_an_identity(data_fixture):
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(
        user=admin, custom_permissions=[(member, "MEMBER")]
    )
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace, role_uid="ADMIN")
    integration_type = integration_type_registry.get("local_baserow")

    integration = IntegrationService().create_integration(
        member,
        integration_type,
        application=application,
        authorized_subject_type="auth.User",
        authorized_subject_id=identity.id,
    )

    assert integration.authorized_subject == identity


def _application_acting_as(data_fixture, authorized_by: str):
    """
    Creates an application whose integration acts as an identity or as the admin.

    :param authorized_by: Either `identity` or `admin`.
    :return: The application and the admin, member and identity of its workspace.
    """

    people = {"admin": data_fixture.create_user(), "member": data_fixture.create_user()}
    workspace = data_fixture.create_workspace(
        user=people["admin"], custom_permissions=[(people["member"], "MEMBER")]
    )
    people["identity"] = data_fixture.create_identity(workspace=workspace)
    application = data_fixture.create_builder_application(workspace=workspace)
    subject = (
        "authorized_identity" if authorized_by == "identity" else "authorized_user"
    )
    data_fixture.create_local_baserow_integration(
        application=application, **{subject: people[authorized_by]}
    )
    return application, people


@pytest.mark.django_db
@pytest.mark.parametrize(
    "authorized_by,copied_by,acts_as",
    [
        ("identity", "admin", "identity"),
        ("identity", "member", "identity"),
        ("admin", "member", "admin"),
    ],
)
def test_a_copy_keeps_the_identity_for_members_who_may_bind_it(
    data_fixture, authorized_by, copied_by, acts_as
):
    application, people = _application_acting_as(data_fixture, authorized_by)

    copy = CoreHandler().duplicate_application(people[copied_by], application)

    integration = copy.integrations.get().specific
    assert integration.authorized_subject_id == people[acts_as].id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "authorized_by,restored_by,acts_as",
    [
        ("identity", "admin", "identity"),
        ("identity", "member", "identity"),
        ("admin", "member", "admin"),
    ],
)
def test_a_restored_snapshot_keeps_the_identity_for_members_who_may_bind_it(
    data_fixture, authorized_by, restored_by, acts_as
):
    application, people = _application_acting_as(data_fixture, authorized_by)
    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=application,
        name="Before",
        created_by=people["admin"],
    )
    snapshots = SnapshotHandler()
    snapshots.perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()

    restored = snapshots.perform_restore(
        snapshot, Progress(total=100), restored_by=people[restored_by]
    )

    integration = restored.integrations.get().specific
    assert integration.authorized_subject_id == people[acts_as].id


@pytest.mark.django_db
def test_update_local_baserow_integration_reauthorizes_with_current_user(
    data_fixture,
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    identity = data_fixture.create_identity(
        workspace=application.workspace, name="Writer", role_uid="ADMIN"
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )

    updated_integration = (
        IntegrationService()
        .update_integration(
            user,
            integration,
            authorized_subject_type=None,
            authorized_subject_id=None,
        )
        .integration
    )

    assert updated_integration.authorized_subject == user


@pytest.mark.django_db
def test_update_local_baserow_integration_does_not_reauthorize_a_trashed_identity(
    data_fixture,
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    identity = data_fixture.create_identity(
        workspace=application.workspace, name="Writer", role_uid="ADMIN"
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, authorized_identity=identity
    )
    identity.profile.trashed = True
    identity.profile.save(update_fields=["trashed"])

    updated_integration = (
        IntegrationService()
        .update_integration(
            user,
            integration,
            name="Renamed integration",
            authorized_subject_type=None,
            authorized_subject_id=None,
        )
        .integration
    )

    assert updated_integration.name == "Renamed integration"
    assert updated_integration.authorized_subject_type == "auth.User"
    assert updated_integration.authorized_subject_id == identity.id
    assert updated_integration.authorized_subject is None


@pytest.mark.django_db
def test_import_legacy_authorized_user_reauthorizes_the_importing_user(data_fixture):
    importing_user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=importing_user)
    integration_type = integration_type_registry.get("local_baserow")

    imported = integration_type.import_serialized(
        application,
        {
            "id": 1,
            "name": "Legacy local Baserow",
            "order": "1.00000000000000000000",
            "type": "local_baserow",
            "authorized_user": "former-user@example.com",
        },
        {"import_workspace_id": application.workspace_id},
    )
    integration_type.after_import(importing_user, imported)
    imported.refresh_from_db()

    assert imported.authorized_subject == importing_user
    assert imported.authorized_subject_type == "auth.User"
    assert imported.authorized_subject_id == importing_user.id


@pytest.mark.django_db
def test_import_legacy_authorization_reuses_workspace_users(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration_type = integration_type_registry.get("local_baserow")
    cache = {}
    id_mapping = {"import_workspace_id": application.workspace_id}

    with CaptureQueriesContext(connection) as queries:
        for integration_id in (1, 2):
            imported = integration_type.import_serialized(
                application,
                {
                    "id": integration_id,
                    "name": "Legacy local Baserow",
                    "order": "1.00000000000000000000",
                    "type": "local_baserow",
                    "authorized_user": user.username,
                },
                id_mapping,
                cache=cache,
            )
            assert imported.authorized_subject_type == "auth.User"
            assert imported.authorized_subject_id == user.id

    user_queries = [query for query in queries if 'FROM "auth_user"' in query["sql"]]
    assert len(user_queries) == 1


@pytest.mark.django_db
def test_admin_deleting_user_clears_their_integration_authorization(data_fixture):
    admin_user = data_fixture.create_user(is_staff=True)
    user_to_delete = data_fixture.create_user()
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user_to_delete
    )
    other_integration = data_fixture.create_local_baserow_integration(
        authorized_user=admin_user
    )

    UserAdminHandler().delete_user(admin_user, user_to_delete.id)

    integration.refresh_from_db()
    assert integration.authorized_subject_type is None
    assert integration.authorized_subject_id is None
    other_integration.refresh_from_db()
    assert other_integration.authorized_subject_id == admin_user.id


@pytest.mark.django_db
def test_get_local_baserow_databases_no_databases(data_fixture):
    user = data_fixture.create_user()
    integration = data_fixture.create_local_baserow_integration(authorized_user=user)

    databases = LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    assert len(databases) == 0


@pytest.mark.django_db
def test_get_local_baserow_databases_with_identity(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    identity = data_fixture.create_identity(
        workspace=workspace, name="Reader", role_uid="ADMIN"
    )
    builder = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user,
        authorized_identity=identity,
        application=builder,
    )
    database = data_fixture.create_database_application(workspace=workspace)
    data_fixture.create_database_table(database=database)

    databases = LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    assert [item.id for item in databases] == [database.id]


@pytest.mark.django_db
def test_get_local_baserow_databases(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user, application=builder
    )
    database = data_fixture.create_database_application(
        user=user, workspace=workspace, order=1
    )
    database_2 = data_fixture.create_database_application(
        user=user, workspace=workspace, order=2
    )
    table = data_fixture.create_database_table(database=database, order=1)
    table_2 = data_fixture.create_database_table(database=database_2, order=1)
    table_3 = data_fixture.create_database_table(database=database_2, order=2)

    # Create some unrelated database and tables, that should not be included in the
    # result.
    database_tmp_2 = data_fixture.create_database_application(user=user)
    database_tmp_3 = data_fixture.create_database_application()
    data_fixture.create_database_table(database=database_tmp_2)
    data_fixture.create_database_table(database=database_tmp_3)
    data_fixture.create_database_table()

    databases = LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    assert len(databases) == 2

    assert databases[0].id == database.id
    assert len(databases[0].tables) == 1
    assert databases[0].tables[0].id == table.id

    assert databases[1].id == database_2.id
    assert len(databases[1].tables) == 2
    assert databases[1].tables[0].id == table_2.id
    assert databases[1].tables[1].id == table_3.id


@pytest.mark.django_db
def test_get_local_baserow_databases_number_of_queries(
    data_fixture, django_assert_num_queries, bypass_check_permissions
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user, application=builder
    )
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(database=database)

    with local_cache.context(), CaptureQueriesContext(connection) as queries:
        LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    data_fixture.create_database_table(database=database)
    database_2 = data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    data_fixture.create_database_table(database=database_2)

    with local_cache.context(), CaptureQueriesContext(connection) as queries_2:
        LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    assert len(queries.captured_queries) == len(queries_2.captured_queries)


@pytest.mark.django_db
@pytest.mark.disabled_in_ci
# You must add --run-disabled-in-ci -s to pytest to run this test, you can do this in
# intellij by editing the run config for this test and adding --run-disabled-in-ci -s
# to additional args.
# pytest -k "test_get_local_baserow_databases_performance" -s --run-disabled-in-ci
# 4.500s for 30 x 999 x 100 table/views/fields on Intel(R) Core(TM) i9-9900K
# CPU @ 3.60GHz - # 7200 bogomips
def test_get_local_baserow_databases_performance(data_fixture, api_client, profiler):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user, application=builder
    )
    database = data_fixture.create_database_application(user=user, workspace=workspace)

    table_amount = 30
    views_per_table_amount = 999
    field_amount_per_table = 100

    for i in tqdm(range(table_amount), desc="Tables creation"):
        table = data_fixture.create_database_table(database=database, name=i)

        for j in range(int(views_per_table_amount / 3)):
            data_fixture.create_grid_view(table=table, name=j)

        for j in range(int(views_per_table_amount / 3)):
            data_fixture.create_gallery_view(table=table, name=j)

        for j in range(int(views_per_table_amount / 3)):
            data_fixture.create_form_view(table=table, name=j)

        for j in range(field_amount_per_table):
            data_fixture.create_text_field(table=table)

    print("------TYPE FUNCTION-------")
    with profiler(html_report_name="get_local_baserow_databases_function"):
        LocalBaserowIntegrationType.get_local_baserow_databases(integration)

    print("------SERIALIZATION-------")
    url = reverse("api:integrations:list", kwargs={"application_id": builder.id})
    with profiler(html_report_name="get_local_baserow_databases_serialization"):
        api_client.get(
            url,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )


@pytest.mark.django_db
def test_get_integrations_serializer(
    api_client, data_fixture, bypass_check_permissions
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    database = data_fixture.create_database_application(workspace=workspace)
    # table = data_fixture.create_database_table(database=database)
    table, fields, rows = data_fixture.build_table(
        user=user,
        database=database,
        columns=[
            ("Name", "text"),
        ],
        rows=[
            ["BMW"],
        ],
    )
    view = data_fixture.create_grid_view(table=table, order=2)
    not_sortable_view = data_fixture.create_gallery_view(table=table, order=1)
    not_filterable_and_sortable_view = data_fixture.create_form_view(
        table=table, order=3
    )
    data_fixture.create_local_baserow_integration(application=application)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})

    with CaptureQueriesContext(connection) as queries:
        response = api_client.get(
            url,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert len(response_json) == 1

    assert response_json[0]["context_data"] == {
        "databases": [
            {
                "id": database.id,
                "name": database.name,
                "created_on": database.created_on.isoformat(
                    timespec="microseconds"
                ).replace("+00:00", "Z"),
                "order": database.order,
                "type": "database",
                "workspace": {
                    "id": workspace.id,
                    "name": workspace.name,
                    "generative_ai_models_enabled": {},
                },
                "tables": [
                    {
                        "id": table.id,
                        "name": table.name,
                        "database_id": table.database_id,
                        "is_data_sync": table.is_data_synced_table,
                        "is_two_way_data_sync": table.is_two_way_data_synced_table,
                    }
                ],
                "views": [
                    {
                        "id": not_sortable_view.id,
                        "name": not_sortable_view.name,
                        "table_id": table.id,
                    },
                    {"id": view.id, "name": view.name, "table_id": table.id},
                ],
            },
        ]
    }

    # If we add more views or table we should have the same amount of query
    database_2 = data_fixture.create_database_application(workspace=workspace)
    table_2 = data_fixture.create_database_table(database=database_2)
    data_fixture.create_database_table(database=database_2)

    data_fixture.create_grid_view(table=table_2, order=2)
    data_fixture.create_gallery_view(table=table_2, order=1)
    data_fixture.create_form_view(table=table_2, order=3)

    with CaptureQueriesContext(connection) as queries_2:
        api_client.get(
            url,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    for q in queries_2.captured_queries:
        print(q, "/n")

    assert len(queries.captured_queries) == len(queries_2.captured_queries)


@pytest.mark.django_db
def test_after_import(data_fixture):
    """Test the LocalBaserowIntegrationType::after_import() method."""

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = integration_type_registry.get("local_baserow")

    integration = IntegrationService().create_integration(
        user, integration_type, application=application
    )

    integration.authorized_subject_type = None
    integration.authorized_subject_id = None
    integration.save()

    integration.get_type().after_import(user, integration)

    integration.refresh_from_db()

    assert integration.authorized_subject == user
    assert integration.authorized_subject_type == "auth.User"
    assert integration.authorized_subject_id == user.id


@pytest.mark.django_db
def test_legacy_agent_import_is_rejected_without_reauthorizing(data_fixture):
    application = data_fixture.create_builder_application()
    with pytest.raises(IntegrationImproperlyConfigured, match="Legacy agent"):
        LocalBaserowIntegrationType().import_serialized(
            application,
            {
                "id": 1,
                "type": "local_baserow",
                "name": "Old identity",
                "order": "1.0",
                "authorized_subject_type": "core.Agent",
                "authorized_subject_id": 1,
            },
            {"import_workspace_id": application.workspace_id},
        )
    assert not application.integrations.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
def test_application_copy_batches_identity_permissions(data_fixture, count):
    """The copy checks every distinct identity in a single membership/policy query."""
    from baserow.core.identities.models import IdentityUsagePermissions
    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    application = data_fixture.create_builder_application(workspace=workspace)
    expected = {}
    original = {}
    for index in range(count):
        identity = data_fixture.create_identity(workspace=workspace)
        delegate = member if index % 2 else admin
        IdentityUsagePermissionsHandler.set(
            identity, [{"subject_type": "auth.User", "subject_id": delegate.id}]
        )
        name = f"Integration {index}"
        data_fixture.create_local_baserow_integration(
            application=application, name=name, authorized_identity=identity
        )
        original[name] = identity.id
        expected[name] = identity.id if delegate == member else member.id

    with local_cache.context(), CaptureQueriesContext(connection) as queries:
        copy = CoreHandler().duplicate_application(member, application)

    assert (
        len(
            [
                query
                for query in queries
                if IdentityUsagePermissions._meta.db_table in query["sql"]
            ]
        )
        == 1
    )
    assert {
        item.name: item.specific.authorized_subject_id
        for item in copy.integrations.all()
    } == expected
    assert {
        item.name: item.specific.authorized_subject_id
        for item in application.integrations.all()
    } == original
