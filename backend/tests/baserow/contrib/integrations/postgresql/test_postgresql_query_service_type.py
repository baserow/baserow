from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST

from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.integrations.postgresql.models import (
    PostgreSQLQueryParameter,
    PostgreSQLQueryService,
)
from baserow.contrib.integrations.postgresql.service_types import (
    PostgreSQLQueryServiceType,
)
from baserow.core.postgresql.connection import (
    PostgreSQLQueryError,
    PostgreSQLStatementTimeout,
)
from baserow.core.postgresql.query import InvalidQuery, check_query
from baserow.core.postgresql.schema import TableNotFound
from baserow.core.registries import ImportExportConfig
from baserow.core.services.exceptions import (
    DoesNotExist,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

TABLE = "postgresql_query_customers"


@pytest.fixture
def customers_table():
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")
        cursor.execute(
            f"CREATE TABLE {TABLE} (id SERIAL PRIMARY KEY, name TEXT, "
            "score NUMERIC(6, 2), active BOOLEAN)"
        )
        cursor.execute(
            f"INSERT INTO {TABLE} (name, score, active) VALUES "
            "('Ada', 9.50, true), ('Bob', 7.25, false), ('Cy', 8.00, true)"
        )
    yield TABLE
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")


def create_test_database_integration(data_fixture, **kwargs):
    database = settings.DATABASES["default"]
    return data_fixture.create_postgresql_integration(
        host=database["HOST"],
        port=int(database["PORT"] or 5432),
        database=database["NAME"],
        username=database["USER"],
        password=database["PASSWORD"],
        sslmode=database["OPTIONS"].get("sslmode", "prefer"),
        **kwargs,
    )


def create_query_service(data_fixture, query, parameters=None, **kwargs):
    """
    Creates the service through its type, so its parameters are saved and its
    columns found the way a user's form saves it.
    """

    user = data_fixture.create_user()
    integration = kwargs.pop("integration", None) or create_test_database_integration(
        data_fixture, user=user
    )
    service_type = service_type_registry.get("postgresql_query")
    values = service_type.prepare_values(
        {
            "integration_id": integration.id,
            "query": query,
            "parameters": parameters or [],
            **kwargs,
        },
        user,
    )
    service = service_type.model_class.objects.create(
        **{key: value for key, value in values.items() if key != "parameters"}
    )
    service_type.after_create(service, values)
    service.refresh_from_db()
    return service


def paged_context(offset=0, count=None, **kwargs):
    context = FakeDispatchContext(**kwargs)
    context.range = lambda service: (offset, count)
    return context


def test_postgresql_query_service_type_is_registered():
    service_type = service_type_registry.get("postgresql_query")

    assert isinstance(service_type, PostgreSQLQueryServiceType)
    assert service_type_registry.get_by_model(PostgreSQLQueryService) is service_type


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_finds_the_columns(data_fixture, customers_table):
    service = create_query_service(
        data_fixture, f"SELECT id, name, score, active FROM {customers_table}"
    )

    assert [column["name"] for column in service.columns] == [
        "id",
        "name",
        "score",
        "active",
    ]
    assert service.columns_error == ""

    schema = service.get_type().generate_schema(service)
    assert schema["properties"] == {
        "id": {"type": "integer", "title": "id"},
        "name": {"type": "string", "title": "name"},
        "score": {"type": "string", "title": "score"},
        "active": {"type": "boolean", "title": "active"},
    }


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_list_schema_adds_a_position_without_id(
    data_fixture, customers_table
):
    service = create_query_service(
        data_fixture, f"SELECT name FROM {customers_table}", returns_list=True
    )
    service_type = service.get_type()

    schema = service_type.generate_schema(service)
    assert schema["type"] == "array"
    assert set(schema["items"]["properties"]) == {"name", "_id"}
    assert service_type.get_id_property(service) == "_id"


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_keeps_why_columns_are_unknown(data_fixture):
    service = create_query_service(data_fixture, "SELECT * FROM does_not_exist")

    assert service.columns is None
    assert "does_not_exist" in service.columns_error
    assert service.get_type().generate_schema(service) is None


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_refuses_duplicate_column_names(data_fixture):
    service = create_query_service(data_fixture, "SELECT 1 AS a, 2 AS a")

    assert service.columns is None
    assert '"a"' in service.columns_error


@pytest.mark.django_db
def test_postgresql_query_prepare_values_refuses_writes(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get("postgresql_query")

    with pytest.raises(Exception) as exc_info:
        service_type.prepare_values({"query": "DELETE FROM customers"}, user)
    assert "query" in exc_info.value.detail["detail"]

    with pytest.raises(Exception) as exc_info:
        service_type.prepare_values(
            {
                "query": 'SELECT EXTRACT("epoch FROM now())) AS a; COMMIT; '
                'DELETE FROM customers; --" FROM now())'
            },
            user,
        )
    assert "query" in exc_info.value.detail["detail"]

    with pytest.raises(Exception) as exc_info:
        service_type.prepare_values(
            {
                "query": "SELECT :a",
                "parameters": [
                    {"key": "a", "value": "'1'"},
                    {"key": "a", "value": "'2'"},
                ],
            },
            user,
        )
    assert "parameters" in exc_info.value.detail["detail"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_dispatch_single_binds_parameters(
    data_fixture, customers_table
):
    service = create_query_service(
        data_fixture,
        f"SELECT name, score FROM {customers_table} WHERE name = :name",
        parameters=[{"key": "name", "value": "'Bob'"}],
    )

    result = service.get_type().dispatch(service, FakeDispatchContext())

    assert result.data == {"name": "Bob", "score": "7.25"}


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_parameter_is_never_sql(data_fixture, customers_table):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} WHERE name = :name",
        parameters=[{"key": "name", "value": "\"x' OR '1'='1\""}],
    )

    with pytest.raises(DoesNotExist):
        service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "value",
    [
        "x' OR '1'='1",
        "' OR 1=1 --",
        "1; DROP TABLE postgresql_query_customers",
        "Ada'; SELECT pg_sleep(5); --",
        "%(limit)s",
        "$$ OR true $$",
    ],
)
def test_postgresql_query_value_is_never_sql(data_fixture, customers_table, value):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} WHERE name = :value_1",
        parameters=[{"key": "value_1", "value": repr(value)}],
    )

    with pytest.raises(DoesNotExist):
        service.get_type().dispatch(service, FakeDispatchContext())

    with connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM {customers_table}")
        assert cursor.fetchone()[0] == 3


@pytest.mark.django_db
def test_postgresql_query_prepare_values_refuses_a_value_in_quotes(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get("postgresql_query")

    with pytest.raises(Exception) as exc_info:
        service_type.prepare_values(
            {
                "query": "SELECT * FROM customers WHERE name LIKE '%:value_1%'",
                "parameters": [{"key": "value_1", "value": "'Ada'"}],
            },
            user,
        )
    assert "inside quotes" in exc_info.value.detail["detail"]["query"][0]["detail"]

    # Moving the value out of the quotes is accepted.
    service_type.prepare_values(
        {
            "query": "SELECT * FROM customers WHERE name LIKE '%' || :value_1 || '%'",
            "parameters": [{"key": "value_1", "value": "'Ada'"}],
        },
        user,
    )


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_dispatch_list_paginates(data_fixture, customers_table):
    service = create_query_service(
        data_fixture,
        f"SELECT id, name FROM {customers_table} ORDER BY id",
        returns_list=True,
    )
    service_type = service.get_type()

    first = service_type.dispatch(service, paged_context(count=2)).data
    assert [row["name"] for row in first["results"]] == ["Ada", "Bob"]
    assert first["has_next_page"] is True

    second = service_type.dispatch(service, paged_context(offset=2, count=2)).data
    assert [row["name"] for row in second["results"]] == ["Cy"]
    assert second["has_next_page"] is False


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_dispatch_list_positions_without_id(
    data_fixture, customers_table
):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} ORDER BY name",
        returns_list=True,
    )

    data = service.get_type().dispatch(service, paged_context(offset=1)).data

    assert data["results"] == [{"name": "Bob", "_id": 1}, {"name": "Cy", "_id": 2}]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_dispatch_list_only_record_id(data_fixture, customers_table):
    with_id = create_query_service(
        data_fixture,
        f"SELECT id, name FROM {customers_table} ORDER BY id",
        returns_list=True,
    )
    bob_id = (
        with_id.get_type()
        .dispatch(with_id, FakeDispatchContext())
        .data["results"][1]["id"]
    )
    context = FakeDispatchContext(only_record_id=bob_id)
    with patch.object(context, "is_adhoc_refinable", return_value=True):
        data = with_id.get_type().dispatch(with_id, context).data
    assert data["results"] == [{"id": bob_id, "name": "Bob"}]

    without_id = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} ORDER BY name",
        returns_list=True,
    )
    context = FakeDispatchContext(only_record_id=2)
    with patch.object(context, "is_adhoc_refinable", return_value=True):
        data = without_id.get_type().dispatch(without_id, context).data
    assert data["results"] == [{"name": "Cy", "_id": 2}]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_runs_read_only(data_fixture, customers_table):
    # A function can write, even when called from a SELECT.
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE OR REPLACE FUNCTION postgresql_query_write() RETURNS int "
            f"LANGUAGE sql AS $$ DELETE FROM {customers_table}; SELECT 1 $$"
        )
    try:
        service = create_query_service(
            data_fixture, "SELECT postgresql_query_write() AS written"
        )
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())
        assert "read-only" in exc.value.__cause__.detail

        with connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) FROM {customers_table}")
            assert cursor.fetchone()[0] == 3
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP FUNCTION IF EXISTS postgresql_query_write()")


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_timeout(data_fixture, customers_table):
    service = create_query_service(data_fixture, f"SELECT name FROM {customers_table}")

    with patch(
        "baserow.contrib.integrations.postgresql.service_types.fetch_rows",
        side_effect=PostgreSQLStatementTimeout(),
    ):
        with pytest.raises(RuntimeDispatchException, match="longer than"):
            service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db
def test_postgresql_query_without_integration(data_fixture):
    service = data_fixture.create_service(PostgreSQLQueryService, query="SELECT 1")

    with pytest.raises(ServiceImproperlyConfiguredDispatchException):
        service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db
def test_postgresql_query_sanitize_keeps_what_identifies_rows(data_fixture):
    service = data_fixture.create_service(
        PostgreSQLQueryService,
        query="SELECT 1",
        returns_list=True,
        columns=[{"name": "id", "oid": 23}, {"name": "name", "oid": 25}],
    )
    result = {
        "results": [{"id": 1, "name": "Ada", "secret": "x"}],
        "has_next_page": False,
    }

    assert service.get_type().sanitize_result(service, result, ["name"]) == {
        "results": [{"id": 1, "name": "Ada"}],
        "has_next_page": False,
    }


@pytest.mark.django_db
def test_postgresql_query_export_import(data_fixture):
    service = data_fixture.create_service(
        PostgreSQLQueryService,
        query="SELECT * FROM customers WHERE id = :id",
        returns_list=True,
        columns=[{"name": "id", "oid": 23}],
    )
    PostgreSQLQueryParameter.objects.create(
        service=service, key="id", value={"formula": "'1'", "mode": "simple"}
    )
    service_type = service.get_type()

    serialized = service_type.export_serialized(
        service,
        import_export_config=ImportExportConfig(
            include_permission_data=False, exclude_sensitive_data=False
        ),
    )
    assert serialized["query"] == service.query
    assert [(p["key"], p["value"]["formula"]) for p in serialized["parameters"]] == [
        ("id", "'1'")
    ]

    imported = service_type.import_serialized(
        None, serialized, {}, import_export_config=None
    )

    assert imported.query == service.query
    assert imported.returns_list is True
    assert imported.columns == [{"name": "id", "oid": 23}]
    assert [(p.key, p.value["formula"]) for p in imported.parameters.all()] == [
        ("id", "'1'")
    ]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_data_source_through_api(
    api_client, data_fixture, customers_table
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    integration = create_test_database_integration(
        data_fixture, user=user, application=page.builder
    )
    data_source = DataSourceService().create_data_source(
        user,
        page=page,
        service_type=service_type_registry.get("postgresql_query"),
    )
    url = reverse(
        "api:builder:data_source:item", kwargs={"data_source_id": data_source.id}
    )

    response = api_client.patch(
        url,
        {"query": "DELETE FROM customers"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST, response.json()
    assert response.json() == {
        "error": "ERROR_REQUEST_BODY_VALIDATION",
        "detail": {
            "query": [
                {
                    "detail": "Only SELECT queries are allowed.",
                    "code": "invalid_query",
                }
            ]
        },
    }

    response = api_client.patch(
        url,
        {
            "integration_id": integration.id,
            "query": f"SELECT id, name FROM {customers_table} WHERE score > :min",
            "returns_list": True,
            "parameters": [{"key": "min", "value": {"formula": "'7.5'"}}],
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response_json = response.json()
    assert response_json["type"] == "postgresql_query"
    assert response_json["returns_list"] is True
    assert response_json["columns_error"] == ""
    assert [p["key"] for p in response_json["parameters"]] == ["min"]
    assert set(response_json["schema"]["items"]["properties"]) == {"id", "name"}

    dispatch_url = reverse(
        "api:builder:data_source:dispatch", kwargs={"data_source_id": data_source.id}
    )
    response = api_client.post(
        dispatch_url, {}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert sorted(row["name"] for row in response.json()["results"]) == ["Ada", "Cy"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_finds_the_columns_again_for_another_integration(
    api_client, data_fixture, customers_table
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    integration = create_test_database_integration(
        data_fixture, user=user, application=page.builder
    )
    other_integration = create_test_database_integration(
        data_fixture, user=user, application=page.builder
    )
    other_integration.database = "postgresql_query_other_database"
    other_integration.save()
    data_source = DataSourceService().create_data_source(
        user,
        page=page,
        service_type=service_type_registry.get("postgresql_query"),
    )
    url = reverse(
        "api:builder:data_source:item", kwargs={"data_source_id": data_source.id}
    )

    response = api_client.patch(
        url,
        {
            "integration_id": other_integration.id,
            "query": f"SELECT id, name FROM {customers_table}",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["columns_error"] != ""
    assert response.json()["schema"] is None

    response = api_client.patch(
        url,
        {"integration_id": integration.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["columns_error"] == ""
    assert set(response.json()["schema"]["properties"]) == {"id", "name"}

    response = api_client.patch(
        url,
        {"integration_id": other_integration.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["columns_error"] != ""
    assert response.json()["schema"] is None


def context_with_test_values(test_values):
    context = FakeDispatchContext()
    context.test_values = test_values
    return context


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_test_value_stands_in_for_its_formula(
    data_fixture, customers_table
):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} WHERE name = :value_1",
        parameters=[{"key": "value_1", "value": "'Ada'"}],
    )

    result = service.get_type().dispatch(
        service,
        context_with_test_values({service.id: {"value_1": "Bob", "other": "Cy"}}),
    )
    assert result.data == {"name": "Bob"}

    # Only the values given for this service are used.
    result = service.get_type().dispatch(
        service, context_with_test_values({service.id + 1: {"value_1": "Bob"}})
    )
    assert result.data == {"name": "Ada"}


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_test_value_is_never_sql(data_fixture, customers_table):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} WHERE name = :value_1",
        parameters=[{"key": "value_1", "value": "'Ada'"}],
    )

    with pytest.raises(DoesNotExist):
        service.get_type().dispatch(
            service, context_with_test_values({service.id: {"value_1": "x' OR '1'='1"}})
        )


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_simulate_dispatch_with_test_values(
    api_client, data_fixture, customers_table
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(
        user=user, path="/", query_params=[{"name": "name", "type": "text"}]
    )
    integration = create_test_database_integration(
        data_fixture, user=user, application=page.builder
    )
    data_source = DataSourceService().create_data_source(
        user,
        page=page,
        service_type=service_type_registry.get("postgresql_query"),
        integration_id=integration.id,
        query=f"SELECT name FROM {customers_table} WHERE name = :value_1",
        returns_list=True,
        parameters=[
            {
                "key": "value_1",
                "value": {"formula": "get('page_parameter.name')", "mode": "simple"},
            }
        ],
    )
    url = reverse(
        "api:builder:data_source:simulate-dispatch",
        kwargs={"data_source_id": data_source.id},
    )

    def simulate(body):
        return api_client.post(
            url, body, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
        )

    def sample_names():
        service = data_source.service.specific
        service.refresh_from_db()
        return [row["name"] for row in service.sample_data["data"]["results"]]

    # The page parameter has no value, so nothing matches.
    response = simulate({"metadata": {"page_parameter": {"name": None}}})
    assert response.status_code == HTTP_200_OK, response.json()
    assert sample_names() == []

    response = simulate(
        {
            "metadata": {"page_parameter": {"name": None}},
            "test_values": {"value_1": "Bob"},
        }
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert sample_names() == ["Bob"]

    # The test value is used for that test only.
    service = data_source.service.specific
    assert [
        (parameter.key, parameter.value["formula"])
        for parameter in service.parameters.all()
    ] == [("value_1", "get('page_parameter.name')")]

    response = simulate({"test_values": {"value_1": "x' OR '1'='1"}})
    assert response.status_code == HTTP_200_OK, response.json()
    assert sample_names() == []

    response = simulate({"test_values": ["Bob"]})
    assert response.status_code == HTTP_400_BAD_REQUEST, response.json()
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"


@pytest.mark.django_db
def test_postgresql_query_public_serializer_hides_the_query(data_fixture):
    service_type = service_type_registry.get("postgresql_query")
    serializer_class = service_type.get_serializer_class(
        request_serializer=False, extra_params={}
    )

    assert "query" in serializer_class().fields
    assert service_type.public_serializer_field_names == ["returns_list"]


@pytest.mark.django_db
@pytest.mark.parametrize("body", [{}, {"query": "SELECT 1 AS a"}])
def test_postgresql_query_data_source_from_another_type(api_client, data_fixture, body):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        page=page
    )

    response = api_client.patch(
        reverse(
            "api:builder:data_source:item", kwargs={"data_source_id": data_source.id}
        ),
        {"type": "postgresql_query", **body},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["type"] == "postgresql_query"
    assert response.json()["query"] == body.get("query", "")


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_only_record_id_must_be_a_number(
    data_fixture, customers_table
):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} ORDER BY name",
        returns_list=True,
    )

    context = FakeDispatchContext(only_record_id="²")
    with patch.object(context, "is_adhoc_refinable", return_value=True):
        data = service.get_type().dispatch(service, context).data

    assert data["results"] == []


@pytest.mark.django_db
def test_postgresql_query_export_without_sensitive_data(data_fixture):
    service = data_fixture.create_service(
        PostgreSQLQueryService, query="SELECT * FROM customers WHERE code = :code"
    )
    PostgreSQLQueryParameter.objects.create(
        service=service, key="code", value={"formula": "'secret'", "mode": "simple"}
    )

    serialized = service.get_type().export_serialized(
        service,
        import_export_config=ImportExportConfig(
            include_permission_data=False, exclude_sensitive_data=True
        ),
    )

    assert serialized["parameters"] == [{"key": "code", "value": None}]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_test_value_can_be_a_list(data_fixture, customers_table):
    service = create_query_service(
        data_fixture,
        f"SELECT name FROM {customers_table} WHERE name = ANY(:value_1) ORDER BY name",
        parameters=[{"key": "value_1", "value": {"formula": "", "mode": "simple"}}],
        returns_list=True,
    )
    context = context_with_test_values({service.id: {"value_1": ["Ada", "Cy"]}})

    data = service.get_type().dispatch(service, context).data

    assert [row["name"] for row in data["results"]] == ["Ada", "Cy"]


def test_postgresql_query_object_value_binds_as_json():
    from baserow.contrib.integrations.postgresql.service_types import (
        ensure_query_value,
    )

    assert ensure_query_value({"a": 1, "b": None}) == '{"a": 1, "b": null}'
    assert ensure_query_value([{"a": 1}]) == ['{"a": 1}']


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_test_finds_the_columns_again(
    api_client, data_fixture, customers_table
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    integration = create_test_database_integration(
        data_fixture, user=user, application=page.builder
    )
    data_source = DataSourceService().create_data_source(
        user,
        page=page,
        service_type=service_type_registry.get("postgresql_query"),
        integration_id=integration.id,
        query=f"SELECT id, name FROM {customers_table}",
        returns_list=True,
    )
    # As saved while the database couldn't be reached.
    PostgreSQLQueryService.objects.filter(id=data_source.service_id).update(
        columns=None, columns_error="Could not connect to the PostgreSQL database."
    )

    response = api_client.post(
        reverse(
            "api:builder:data_source:simulate-dispatch",
            kwargs={"data_source_id": data_source.id},
        ),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["columns_error"] == ""
    assert set(response.json()["schema"]["items"]["properties"]) == {"id", "name"}
    service = PostgreSQLQueryService.objects.get(id=data_source.service_id)
    assert [column["name"] for column in service.columns] == ["id", "name"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_lists_and_describes_tables(
    data_fixture, customers_table, monkeypatch
):
    # The test database can hold more tables than are listed.
    monkeypatch.setattr("baserow.core.postgresql.schema.MAX_LISTED_TABLES", 100_000)
    service = create_query_service(data_fixture, "")
    service_type = service.get_type()

    assert customers_table in service_type.list_tables(service)
    assert service_type.describe_table(service, customers_table) == [
        {
            "name": customers_table,
            "columns": [
                {"name": "id", "type": "integer", "nullable": False},
                {"name": "name", "type": "text", "nullable": True},
                {"name": "score", "type": "numeric(6,2)", "nullable": True},
                {"name": "active", "type": "boolean", "nullable": True},
            ],
            "primary_key": ["id"],
            "foreign_keys": [],
        }
    ]
    with pytest.raises(TableNotFound):
        service_type.describe_table(service, "postgresql_query_missing")


@pytest.mark.django_db
def test_postgresql_query_tables_need_an_integration(data_fixture):
    service = PostgreSQLQueryService.objects.create(query="")

    with pytest.raises(ServiceImproperlyConfiguredDispatchException):
        service.get_type().list_tables(service)


@pytest.mark.django_db(transaction=True)
def test_check_query_runs_the_query_without_reading_a_row(
    data_fixture, customers_table
):
    service = create_query_service(data_fixture, "")
    config = service.get_type().get_connection_config(service)

    columns = check_query(
        config,
        f"SELECT id, name FROM {customers_table} WHERE score > :min",
        statement_timeout=5,
    )

    assert [column["name"] for column in columns] == ["id", "name"]
    with pytest.raises(PostgreSQLQueryError) as error:
        check_query(
            config, f"SELECT nickname FROM {customers_table}", statement_timeout=5
        )
    assert "nickname" in error.value.detail
    with pytest.raises(InvalidQuery):
        check_query(config, f"DELETE FROM {customers_table}", statement_timeout=5)
