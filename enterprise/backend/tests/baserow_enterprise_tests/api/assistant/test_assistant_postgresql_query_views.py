from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

import pytest

from baserow.core.postgresql.connection import PostgreSQLConnectionFailed
from baserow.core.postgresql.schema import TableNotFound
from baserow.core.services.registries import service_type_registry
from baserow_enterprise.assistant.exceptions import (
    PostgreSQLQueryGenerationFailed,
    PostgreSQLQueryNotSupported,
)

VIEWS = "baserow_enterprise.api.assistant.views"
RUN = "baserow_enterprise.assistant.actions.run_postgresql_query_request"


def _data_source(data_fixture, user):
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    return data_fixture.create_builder_data_source(
        page=page,
        service_model_class=service_type_registry.get("postgresql_query").model_class,
    )


def _post(api_client, token, prompt="orders of this customer", **parameters):
    return api_client.post(
        reverse("assistant:actions"),
        data={
            "action": "generate_postgresql_query",
            "prompt": prompt,
            "parameters": parameters,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch(RUN)
def test_generate_postgresql_query_returns_the_query(
    mock_run, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    data_source = _data_source(enterprise_data_fixture, user)
    answer = {
        "query": "SELECT id FROM orders WHERE customer_id = :id ORDER BY id",
        "parameters": [{"name": "id", "formula": "get('page_parameter.id')"}],
        "returns_list": True,
        "summary": "Lists the orders of the customer.",
    }
    mock_run.return_value = answer

    response = _post(
        api_client, token, kind="builder_data_source", id=data_source.id, table="orders"
    )

    assert response.status_code == 200, response.json()
    assert response.json() == {
        "changed": False,
        "summary": "Lists the orders of the customer.",
        "result": answer,
    }
    args, kwargs = mock_run.call_args
    assert args[1:] == (
        "builder_data_source",
        data_source.id,
        "orders",
        "orders of this customer",
    )
    assert args[0].workspace.id == data_source.page.builder.workspace_id
    assert kwargs["model_profile"] is mock_resolve.return_value
    mock_check.assert_called_once_with(model_profile=mock_resolve.return_value)


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch(RUN)
def test_generate_postgresql_query_errors(
    mock_run, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    data_source = _data_source(enterprise_data_fixture, user)

    response = _post(
        api_client, token, kind="builder_data_source", id=0, table="orders"
    )
    assert response.status_code == 404
    assert (
        response.json()["error"]
        == "ERROR_ASSISTANT_SERVICE_FILTER_TARGET_DOES_NOT_EXIST"
    )

    _, other_token = enterprise_data_fixture.create_user_and_token()
    response = _post(
        api_client,
        other_token,
        kind="builder_data_source",
        id=data_source.id,
        table="orders",
    )
    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_USER_NOT_IN_GROUP"

    for exception, status, error in [
        (TableNotFound("orders"), 404, "ERROR_POSTGRESQL_TABLE_NOT_FOUND"),
        (PostgreSQLConnectionFailed(), 400, "ERROR_POSTGRESQL_CONNECTION_FAILED"),
        (
            PostgreSQLQueryNotSupported(),
            400,
            "ERROR_ASSISTANT_POSTGRESQL_QUERY_NOT_SUPPORTED",
        ),
        (
            PostgreSQLQueryGenerationFailed(),
            400,
            "ERROR_ASSISTANT_POSTGRESQL_QUERY_GENERATION_FAILED",
        ),
    ]:
        mock_run.side_effect = exception
        response = _post(
            api_client,
            token,
            kind="builder_data_source",
            id=data_source.id,
            table="orders",
        )
        assert response.status_code == status, response.json()
        assert response.json()["error"] == error


@pytest.mark.django_db
@pytest.mark.parametrize(
    "parameters",
    [
        {},
        {"kind": "builder_data_source", "id": 1},
        {"kind": "unknown", "id": 1, "table": "orders"},
        {"table": "orders"},
        {"kind": "builder_data_source", "id": 1, "table": ""},
    ],
)
@patch(RUN)
def test_generate_postgresql_query_rejects_invalid_parameters(
    mock_run, api_client, enterprise_data_fixture, parameters
):
    _, token = enterprise_data_fixture.create_user_and_token()

    response = _post(api_client, token, **parameters)

    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    mock_run.assert_not_called()


IDEAS = "baserow_enterprise.assistant.actions.run_postgresql_query_ideas_request"


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch(IDEAS)
def test_suggest_postgresql_queries_returns_the_ideas_without_a_request(
    mock_ideas, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    data_source = _data_source(enterprise_data_fixture, user)
    ideas = {
        "ideas": [
            {
                "title": "Orders of this customer",
                "request": "The orders whose customer_id is the page parameter id",
                "uses": ["page_parameter.id"],
            }
        ]
    }
    mock_ideas.return_value = ideas

    response = api_client.post(
        reverse("assistant:actions"),
        data={
            "action": "suggest_postgresql_queries",
            "parameters": {
                "kind": "builder_data_source",
                "id": data_source.id,
                "table": "orders",
            },
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    assert response.json() == {"changed": False, "summary": "", "result": ideas}
    args, kwargs = mock_ideas.call_args
    assert args[1:] == ("builder_data_source", data_source.id, "orders")
    assert kwargs["model_profile"] is mock_resolve.return_value


@pytest.mark.django_db
@patch(RUN)
def test_generate_postgresql_query_needs_a_request(
    mock_run, api_client, enterprise_data_fixture
):
    _, token = enterprise_data_fixture.create_user_and_token()

    response = _post(
        api_client, token, prompt="  ", kind="builder_data_source", id=1, table="orders"
    )

    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert "prompt" in response.json()["detail"]
    mock_run.assert_not_called()
