from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test.utils import override_settings
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.integrations.postgresql.models import PostgreSQLIntegration
from baserow.core.integrations.exceptions import IntegrationCredentialRequired
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.registries import ImportExportConfig

CONNECTION_FIELDS = ["host", "port", "database", "username", "password", "sslmode"]


@pytest.mark.django_db
def test_postgresql_integration_creation(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("postgresql"),
        application=application,
        host="db.example.com",
        port=6543,
        database="shop",
        username="reader",
        password="secret",
        sslmode="verify-full",
    )

    integration = PostgreSQLIntegration.objects.get(id=integration.id)
    assert integration.host == "db.example.com"
    assert integration.port == 6543
    assert integration.database == "shop"
    assert integration.username == "reader"
    assert integration.password == "secret"
    assert integration.sslmode == "verify-full"

    config = integration.get_connection_config()
    assert config.host == "db.example.com"
    assert config.password == "secret"


@pytest.mark.django_db
def test_postgresql_integration_defaults(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration = IntegrationService().create_integration(
        user, integration_type_registry.get("postgresql"), application=application
    )

    assert integration.port == 5432
    assert integration.sslmode == "prefer"
    assert integration.password == ""


@pytest.mark.django_db
def test_postgresql_integration_password_is_encrypted_at_rest(data_fixture):
    integration = data_fixture.create_postgresql_integration(password="very-secret")

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT password FROM {PostgreSQLIntegration._meta.db_table} "
            "WHERE integration_ptr_id = %s",
            [integration.id],
        )
        stored = cursor.fetchone()[0]

    assert stored
    assert "very-secret" not in stored
    assert PostgreSQLIntegration.objects.get(id=integration.id).password == (
        "very-secret"
    )


@pytest.mark.django_db
def test_postgresql_integration_supported_application_types(data_fixture):
    integration_type = integration_type_registry.get("postgresql")
    supported = {
        application_type: integration_type.supports_application_type(
            type("ApplicationType", (), {"type": application_type})
        )
        for application_type in [
            "builder",
            "automation",
            "shared",
            "agent",
            "database",
        ]
    }
    assert supported == {
        "builder": True,
        "automation": True,
        "shared": True,
        "agent": False,
        "database": False,
    }


@pytest.mark.django_db
def test_postgresql_integration_can_be_a_workspace_integration(data_fixture):
    user = data_fixture.create_user()
    shared_application = data_fixture.create_shared_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("postgresql"),
        shared_application,
        host="db.example.com",
        database="shop",
        username="reader",
    )

    assert integration.application_id == shared_application.id


@pytest.mark.django_db
def test_postgresql_integration_api_never_returns_the_password(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = api_client.post(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        {
            "type": "postgresql",
            "name": "Shop",
            "host": "db.example.com",
            "port": 5432,
            "database": "shop",
            "username": "reader",
            "password": "secret",
            "sslmode": "require",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    assert "password" not in response_json
    assert response_json["has_password"] is True
    assert response_json["host"] == "db.example.com"
    assert response_json["sslmode"] == "require"

    response = api_client.get(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert "secret" not in response.content.decode()


@pytest.mark.django_db
def test_postgresql_integration_rejects_invalid_values(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})

    for values in [{"port": 70000}, {"port": 0}, {"sslmode": "sometimes"}]:
        response = api_client.post(
            url,
            {"type": "postgresql", "name": "Shop", **values},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST, values


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        {"host": "evil.example.com"},
        {"port": 1234},
        {"database": "other"},
        {"username": "writer"},
        {"sslmode": "disable"},
    ],
)
def test_postgresql_integration_target_change_requires_password(data_fixture, change):
    user = data_fixture.create_user()
    integration = data_fixture.create_postgresql_integration(
        user=user, sslmode="verify-full"
    )

    with pytest.raises(IntegrationCredentialRequired):
        IntegrationService().update_integration(user, integration, **change)

    IntegrationService().update_integration(
        user, integration, password="new-secret", **change
    )
    updated = PostgreSQLIntegration.objects.get(id=integration.id)
    for name, value in change.items():
        assert getattr(updated, name) == value
    assert updated.password == "new-secret"


@pytest.mark.django_db
def test_postgresql_integration_name_change_keeps_password(data_fixture):
    user = data_fixture.create_user()
    integration = data_fixture.create_postgresql_integration(user=user)

    IntegrationService().update_integration(user, integration, name="Renamed")

    integration = PostgreSQLIntegration.objects.get(id=integration.id)
    assert integration.name == "Renamed"
    assert integration.password == "secret"


@pytest.mark.django_db
def test_postgresql_integration_export_excludes_connection(data_fixture):
    integration = data_fixture.create_postgresql_integration()
    integration_type = integration_type_registry.get("postgresql")

    serialized = integration_type.export_serialized(
        integration,
        import_export_config=ImportExportConfig(
            include_permission_data=False, reduce_disk_space_usage=True
        ),
    )
    for name in CONNECTION_FIELDS:
        assert serialized[name] is None, name

    imported = integration_type.import_serialized(
        data_fixture.create_builder_application(), serialized, {}
    )
    imported = PostgreSQLIntegration.objects.get(id=imported.id)
    assert imported.host == ""
    assert imported.port == 5432
    assert imported.database == ""
    assert imported.username == ""
    assert imported.password == ""
    assert imported.sslmode == "prefer"


@pytest.mark.django_db
def test_postgresql_integration_duplicate_keeps_connection(data_fixture):
    integration = data_fixture.create_postgresql_integration(sslmode="require")
    integration_type = integration_type_registry.get("postgresql")

    serialized = integration_type.export_serialized(
        integration,
        import_export_config=ImportExportConfig(
            include_permission_data=True,
            reduce_disk_space_usage=False,
            is_duplicate=True,
            exclude_sensitive_data=False,
        ),
    )
    imported = integration_type.import_serialized(
        data_fixture.create_builder_application(), serialized, {}
    )
    imported = PostgreSQLIntegration.objects.get(id=imported.id)
    assert imported.host == "db.example.com"
    assert imported.password == "secret"
    assert imported.sslmode == "require"


def _test_database_settings(**kwargs):
    database = settings.DATABASES["default"]
    return {
        "host": database["HOST"],
        "port": database["PORT"] or 5432,
        "database": database["NAME"],
        "username": database["USER"],
        "password": database["PASSWORD"],
        "sslmode": database["OPTIONS"].get("sslmode", "prefer"),
        **kwargs,
    }


def _test_database_integration(data_fixture, **kwargs):
    return data_fixture.create_postgresql_integration(
        **_test_database_settings(**kwargs)
    )


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
def test_postgresql_integration_test_connection(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    integration = _test_database_integration(data_fixture, user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        assert response.json() == {"server_version": cursor.fetchone()[0]}


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
def test_postgresql_integration_test_connection_wrong_password(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    integration = _test_database_integration(
        data_fixture, user=user, password="not-the-password"
    )

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_POSTGRESQL_CONNECTION_FAILED"
    assert response.json()["detail"].startswith("Could not connect")


@pytest.mark.django_db
def test_postgresql_integration_reaches_private_hosts_with_the_integrations_setting(
    data_fixture,
):
    integration = data_fixture.create_postgresql_integration(host="10.0.0.1")

    # The PostgreSQL data sync's setting doesn't apply to integrations.
    with override_settings(
        INTEGRATIONS_ALLOW_PRIVATE_ADDRESS=False,
        BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True,
    ):
        assert integration.get_connection_config().allow_private_address is False
    with override_settings(INTEGRATIONS_ALLOW_PRIVATE_ADDRESS=True):
        assert integration.get_connection_config().allow_private_address is True


@pytest.mark.django_db
def test_postgresql_integration_test_connection_blocks_private_hosts(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    integration = data_fixture.create_postgresql_integration(user=user, host="10.0.0.1")

    with (
        override_settings(TESTS=False, INTEGRATIONS_ALLOW_PRIVATE_ADDRESS=False),
        patch("baserow.core.postgresql.connection.psycopg.connect") as connect,
    ):
        response = api_client.post(
            reverse("api:postgresql_integration:test", args=[integration.id]),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["detail"] == "It's not allowed to connect to this hostname."
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_connection_other_workspace(
    api_client, data_fixture
):
    integration = data_fixture.create_postgresql_integration()
    _, token = data_fixture.create_user_and_token()

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test", args=[integration.id]),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_connection_other_type(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    integration = data_fixture.create_smtp_integration(user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_INTEGRATION_DOES_NOT_EXIST"


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
def test_postgresql_integration_test_connection_with_unsaved_changes(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    integration = _test_database_integration(
        data_fixture, user=user, database="not-the-database", password="wrong"
    )
    settings_ = _test_database_settings()

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        {"database": settings_["database"], "password": settings_["password"]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert "server_version" in response.json()
    integration.refresh_from_db()
    assert integration.database == "not-the-database"
    assert integration.password == "wrong"


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
def test_postgresql_integration_test_connection_blank_password_is_the_stored_one(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    integration = _test_database_integration(data_fixture, user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        {"database": _test_database_settings()["database"], "password": ""},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        {"host": "other.example.com"},
        {"port": 6543},
        {"database": "other"},
        {"username": "writer"},
        {"sslmode": "disable"},
    ],
)
def test_postgresql_integration_test_connection_target_change_requires_password(
    api_client, data_fixture, change
):
    user, token = data_fixture.create_user_and_token()
    integration = data_fixture.create_postgresql_integration(
        user=user, host="db.example.com", port=5432, sslmode="require"
    )

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test", args=[integration.id]),
            {**change, "password": ""},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INTEGRATION_CREDENTIAL_REQUIRED"
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_connection_rejects_invalid_values(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    integration = data_fixture.create_postgresql_integration(user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test", args=[integration.id]),
        {"port": 0, "sslmode": "sometimes"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert set(response.json()["detail"]) == {"port", "sslmode"}


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
@pytest.mark.parametrize("shared", [False, True])
def test_postgresql_integration_test_unsaved_connection(
    api_client, data_fixture, shared
):
    user, token = data_fixture.create_user_and_token()
    if shared:
        application = data_fixture.create_shared_application(user=user)
    else:
        application = data_fixture.create_builder_application(user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test_unsaved"),
        {"application_id": application.id, **_test_database_settings()},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        assert response.json() == {"server_version": cursor.fetchone()[0]}
    assert PostgreSQLIntegration.objects.count() == 0


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False)
def test_postgresql_integration_test_unsaved_connection_wrong_password(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = api_client.post(
        reverse("api:postgresql_integration:test_unsaved"),
        {
            "application_id": application.id,
            **_test_database_settings(password="not-the-password"),
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_POSTGRESQL_CONNECTION_FAILED"


@pytest.mark.django_db
def test_postgresql_integration_test_unsaved_connection_blocks_private_hosts(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    with (
        override_settings(TESTS=False, INTEGRATIONS_ALLOW_PRIVATE_ADDRESS=False),
        patch("baserow.core.postgresql.connection.psycopg.connect") as connect,
    ):
        response = api_client.post(
            reverse("api:postgresql_integration:test_unsaved"),
            {
                "application_id": application.id,
                "host": "10.0.0.1",
                "database": "db",
                "username": "user",
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["detail"] == "It's not allowed to connect to this hostname."
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_unsaved_connection_other_workspace(
    api_client, data_fixture
):
    application = data_fixture.create_builder_application()
    _, token = data_fixture.create_user_and_token()

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test_unsaved"),
            {
                "application_id": application.id,
                "host": "db.example.com",
                "database": "db",
                "username": "user",
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_unsaved_connection_unknown_application(
    api_client, data_fixture
):
    _, token = data_fixture.create_user_and_token()

    response = api_client.post(
        reverse("api:postgresql_integration:test_unsaved"),
        {
            "application_id": 0,
            "host": "db.example.com",
            "database": "db",
            "username": "user",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_APPLICATION_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_postgresql_integration_test_unsaved_connection_unsupported_application(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test_unsaved"),
            {
                "application_id": database.id,
                "host": "db.example.com",
                "database": "db",
                "username": "user",
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_APPLICATION_OPERATION_NOT_SUPPORTED"
    connect.assert_not_called()


def _workspace_member_and_shared_application(data_fixture):
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    return admin, token, shared_application


@pytest.mark.django_db
def test_postgresql_integration_test_connection_needs_workspace_admin(
    api_client, data_fixture
):
    admin, member_token, shared_application = _workspace_member_and_shared_application(
        data_fixture
    )
    integration = data_fixture.create_postgresql_integration(
        user=admin, application=shared_application
    )

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test", args=[integration.id]),
            HTTP_AUTHORIZATION=f"JWT {member_token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    connect.assert_not_called()


@pytest.mark.django_db
def test_postgresql_integration_test_unsaved_connection_needs_workspace_admin(
    api_client, data_fixture
):
    _, member_token, shared_application = _workspace_member_and_shared_application(
        data_fixture
    )

    with patch("baserow.core.postgresql.connection.psycopg.connect") as connect:
        response = api_client.post(
            reverse("api:postgresql_integration:test_unsaved"),
            {
                "application_id": shared_application.id,
                "host": "db.example.com",
                "database": "db",
                "username": "user",
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {member_token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    connect.assert_not_called()
