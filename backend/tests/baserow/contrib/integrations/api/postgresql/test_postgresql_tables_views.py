from django.conf import settings
from django.db import connection
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.integrations.postgresql.models import PostgreSQLQueryService
from baserow.core.services.registries import service_type_registry

TABLE = "postgresql_tables_view_orders"


@pytest.fixture
def orders_table():
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")
        cursor.execute(
            f"CREATE TABLE {TABLE} (id SERIAL PRIMARY KEY, total NUMERIC(8, 2))"
        )
    yield TABLE
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")


def create_postgresql_data_source(data_fixture, user, with_integration=True):
    page = data_fixture.create_builder_page(user=user)
    integration_id = None
    if with_integration:
        database = settings.DATABASES["default"]
        integration_id = data_fixture.create_postgresql_integration(
            user=user,
            application=page.builder,
            host=database["HOST"],
            port=int(database["PORT"] or 5432),
            database=database["NAME"],
            username=database["USER"],
            password=database["PASSWORD"],
            sslmode=database["OPTIONS"].get("sslmode", "prefer"),
        ).id
    return DataSourceService().create_data_source(
        user,
        page=page,
        service_type=service_type_registry.get("postgresql_query"),
        integration_id=integration_id,
    )


def get_tables(api_client, token, data_source_id, kind="builder_data_source"):
    return api_client.get(
        reverse(
            "api:postgresql_integration:tables",
            kwargs={"kind": kind, "owner_id": data_source_id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


def get_table(api_client, token, data_source_id, table):
    return api_client.get(
        reverse(
            "api:postgresql_integration:table",
            kwargs={"kind": "builder_data_source", "owner_id": data_source_id},
        ),
        {"table": table},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db(transaction=True)
def test_postgresql_tables_lists_the_tables(
    api_client, data_fixture, orders_table, monkeypatch
):
    # The test database can hold more tables than are listed.
    monkeypatch.setattr("baserow.core.postgresql.schema.MAX_LISTED_TABLES", 100_000)
    user, token = data_fixture.create_user_and_token()
    data_source = create_postgresql_data_source(data_fixture, user)

    response = get_tables(api_client, token, data_source.id)

    assert response.status_code == HTTP_200_OK, response.json()
    assert orders_table in response.json()["tables"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_tables_of_an_automation_node(
    api_client, data_fixture, orders_table, monkeypatch
):
    monkeypatch.setattr("baserow.core.postgresql.schema.MAX_LISTED_TABLES", 100_000)
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    database = settings.DATABASES["default"]
    integration = data_fixture.create_postgresql_integration(
        user=user,
        application=workflow.automation,
        host=database["HOST"],
        port=int(database["PORT"] or 5432),
        database=database["NAME"],
        username=database["USER"],
        password=database["PASSWORD"],
        sslmode=database["OPTIONS"].get("sslmode", "prefer"),
    )
    node = data_fixture.create_automation_node(
        user=user,
        workflow=workflow,
        service=data_fixture.create_service(
            PostgreSQLQueryService, integration=integration
        ),
    )

    response = get_tables(api_client, token, node.id, kind="automation_node")

    assert response.status_code == HTTP_200_OK, response.json()
    assert orders_table in response.json()["tables"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_table_describes_the_table(api_client, data_fixture, orders_table):
    user, token = data_fixture.create_user_and_token()
    data_source = create_postgresql_data_source(data_fixture, user)

    response = get_table(api_client, token, data_source.id, orders_table)

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json() == {
        "name": orders_table,
        "columns": [
            {"name": "id", "type": "integer", "nullable": False},
            {"name": "total", "type": "numeric(8,2)", "nullable": True},
        ],
        "primary_key": ["id"],
        "foreign_keys": [],
    }

    response = get_table(api_client, token, data_source.id, "postgresql_missing")

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_POSTGRESQL_TABLE_NOT_FOUND"


@pytest.mark.django_db
def test_postgresql_tables_need_to_update_the_data_source(api_client, data_fixture):
    owner = data_fixture.create_user()
    data_source = create_postgresql_data_source(data_fixture, owner)
    _, token = data_fixture.create_user_and_token()

    response = get_tables(api_client, token, data_source.id)

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "PERMISSION_DENIED"


@pytest.mark.django_db
def test_postgresql_tables_of_another_data_source_type(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        user=user
    )

    response = get_tables(api_client, token, data_source.id)

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SERVICE_IMPROPERLY_CONFIGURED"

    response = get_tables(api_client, token, 0)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_SERVICE_TARGET_DOES_NOT_EXIST"

    response = get_tables(api_client, token, data_source.id, kind="unknown")

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_SERVICE_TARGET_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_postgresql_tables_without_integration(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    data_source = create_postgresql_data_source(
        data_fixture, user, with_integration=False
    )

    response = get_tables(api_client, token, data_source.id)

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SERVICE_IMPROPERLY_CONFIGURED"


@pytest.mark.django_db
def test_postgresql_tables_refuse_an_integration_the_dispatch_refuses(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    data_source = create_postgresql_data_source(data_fixture, user)
    service = data_source.service

    # A trashed integration.
    service.integration.trashed = True
    service.integration.save()

    for response in (
        get_tables(api_client, token, data_source.id),
        get_table(api_client, token, data_source.id, TABLE),
    ):
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_SERVICE_IMPROPERLY_CONFIGURED"

    # The integration of another application.
    other = create_postgresql_data_source(data_fixture, user)
    PostgreSQLQueryService.objects.filter(id=service.id).update(
        integration_id=other.service.integration_id
    )

    response = get_tables(api_client, token, data_source.id)

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SERVICE_IMPROPERLY_CONFIGURED"
