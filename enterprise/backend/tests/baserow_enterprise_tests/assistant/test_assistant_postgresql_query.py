"""
Tests for Kuma writing the query of a PostgreSQL data source: what the prompt
shares, how the answer is checked against the database, the retries, and that
nothing is saved. Then Kuma's ideas of what to ask, which only read data the page
offers.
"""

from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import connection

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, is_retry
from pydantic_ai.models.function import FunctionModel

from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.integrations.local_baserow.service_filters.exceptions import (
    ServiceFilterTargetDoesNotExist,
)
from baserow.contrib.integrations.postgresql.models import PostgreSQLQueryService
from baserow.core.exceptions import PermissionException
from baserow.core.postgresql.schema import TableNotFound
from baserow.core.services.registries import service_type_registry
from baserow.core.tools import ToolContext
from baserow_enterprise.assistant import model_profiles
from baserow_enterprise.assistant.exceptions import (
    PostgreSQLQueryGenerationFailed,
    PostgreSQLQueryNotSupported,
)
from baserow_enterprise.assistant.postgresql_query import (
    run_postgresql_query_ideas_request,
    run_postgresql_query_request,
)

CUSTOMERS = "kuma_sql_customers"
ORDERS = "kuma_sql_orders"


@dataclass
class Setup:
    user: Any
    workspace: Any
    page: Any
    data_source: Any


@pytest.fixture
def shop_tables():
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {ORDERS}, {CUSTOMERS}")
        cursor.execute(
            f"CREATE TABLE {CUSTOMERS} (customer_id SERIAL PRIMARY KEY, "
            "name TEXT NOT NULL, email TEXT)"
        )
        cursor.execute(
            f"CREATE TABLE {ORDERS} (order_id SERIAL PRIMARY KEY, customer_id INT "
            f"NOT NULL REFERENCES {CUSTOMERS} (customer_id), total NUMERIC(8, 2), "
            "placed_at TIMESTAMPTZ)"
        )
        cursor.execute(
            f"INSERT INTO {CUSTOMERS} (name, email) VALUES "
            "('Secret Customer', 'secret@example.com')"
        )
    yield
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {ORDERS}, {CUSTOMERS}")


@pytest.fixture
def setup(data_fixture) -> Setup:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(
        builder=builder,
        name="Customer",
        path="/customer/:id",
        path_params=[{"name": "id", "type": "numeric"}],
    )
    database = settings.DATABASES["default"]
    integration = data_fixture.create_postgresql_integration(
        user=user,
        application=builder,
        host=database["HOST"],
        port=int(database["PORT"] or 5432),
        database=database["NAME"],
        username=database["USER"],
        password=database["PASSWORD"],
        sslmode=database["OPTIONS"].get("sslmode", "prefer"),
    )
    data_source = DataSourceService().create_data_source(
        user,
        page=page,
        name="Orders",
        service_type=service_type_registry.get("postgresql_query"),
        integration_id=integration.id,
    )
    return Setup(user, workspace, page, data_source)


def fake_profile(monkeypatch, answers: list[dict]):
    """
    Makes Kuma's model answer with each of the given final results in turn, and
    records the messages it received.
    """

    received = []
    remaining = list(answers)

    def respond(messages, info):
        received.append(messages)
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="final_result",
                    args=remaining.pop(0),
                    tool_call_id=f"result_{len(received)}",
                )
            ]
        )

    monkeypatch.setattr(
        model_profiles, "RetryingModel", lambda model_string: FunctionModel(respond)
    )
    profile = model_profiles.ResolvedAssistantModelProfile(
        model_string="openai:gpt-4.1-mini",
        source="explicit",
        workspace=None,
        database_model=None,
    )
    return profile, received


def retries(messages) -> list[str]:
    return [str(part.content) for part in messages[-1].parts if is_retry(part)]


VALID_ANSWER = {
    "query": (
        f"SELECT o.order_id AS id, o.total, o.placed_at FROM {ORDERS} o "
        "WHERE o.customer_id = :customer_id ORDER BY o.placed_at DESC"
    ),
    "parameters": [{"name": "customer_id", "formula": "get('page_parameter.id')"}],
    "returns_list": True,
    "summary": "Lists the orders of the customer in the page parameter.",
}


@pytest.mark.django_db(transaction=True)
def test_query_is_written_from_the_table_structure(setup, shop_tables, monkeypatch):
    profile, received = fake_profile(monkeypatch, [VALID_ANSWER])

    result = run_postgresql_query_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        "orders of this customer, newest first",
        model_profile=profile,
    )

    assert result == {
        "query": VALID_ANSWER["query"],
        "parameters": [{"name": "customer_id", "formula": "get('page_parameter.id')"}],
        "returns_list": True,
        "summary": "Lists the orders of the customer in the page parameter.",
    }

    prompt = str(received[0])
    # The table, and the table its foreign key points to, are described.
    assert "placed_at" in prompt
    assert f'"name": "{CUSTOMERS}"' in prompt
    assert "orders of this customer, newest first" in prompt
    # Where the query is used: the page, and the builder's rules.
    assert "The data source Orders of an application, on the page Customer" in prompt
    assert "Baserow pages the rows itself" in prompt
    # Nobody logs in to this application, so the user data is left out.
    assert "is_authenticated" not in prompt
    # Never a row, nor how to connect.
    assert "Secret Customer" not in prompt
    assert "secret@example.com" not in prompt
    assert settings.DATABASES["default"]["PASSWORD"] not in prompt

    # Nothing is saved: the editor applies the query.
    service = PostgreSQLQueryService.objects.get(id=setup.data_source.service_id)
    assert service.query == ""
    assert service.parameters.count() == 0


@pytest.mark.django_db(transaction=True)
def test_only_the_table_and_the_tables_it_links_to_are_named(
    setup, shop_tables, monkeypatch
):
    regions = "kuma_sql_regions"
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE TABLE {regions} (region_id INT PRIMARY KEY)")
        cursor.execute(
            f"ALTER TABLE {CUSTOMERS} ADD COLUMN region_id INT "
            f"REFERENCES {regions} (region_id)"
        )
    try:
        profile, received = fake_profile(monkeypatch, [VALID_ANSWER])
        run_postgresql_query_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            "orders of this customer",
            model_profile=profile,
        )
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {CUSTOMERS} DROP COLUMN region_id")
            cursor.execute(f"DROP TABLE {regions}")

    prompt = str(received[0])
    assert ORDERS in prompt
    assert CUSTOMERS in prompt
    # The customers table links to the regions, which is two links away.
    assert regions not in prompt


@pytest.mark.django_db(transaction=True)
def test_every_problem_is_sent_back_to_the_agent(setup, shop_tables, monkeypatch):
    profile, received = fake_profile(
        monkeypatch,
        [
            {
                "query": (
                    f"SELECT order_id, nickname FROM {ORDERS} "
                    "WHERE customer_id = :customer AND total > :min"
                ),
                "parameters": [
                    {"name": "customer", "formula": "get('page_parameter.slug')"},
                    {"name": "unused", "formula": "'1'"},
                ],
                "returns_list": True,
                "summary": "Lists the orders.",
            },
            VALID_ANSWER,
        ],
    )

    result = run_postgresql_query_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        "orders of this customer",
        model_profile=profile,
    )

    assert result["query"] == VALID_ANSWER["query"]
    [feedback] = retries(received[1])
    assert ":min, which has no formula" in feedback
    assert "'unused' isn't used" in feedback
    assert "'slug' is not a parameter of the page" in feedback
    assert "A list needs an ORDER BY." in feedback
    assert 'column "nickname" does not exist' in feedback


@pytest.mark.django_db(transaction=True)
def test_a_list_must_return_an_id(setup, shop_tables, monkeypatch):
    profile, received = fake_profile(
        monkeypatch,
        [
            {**VALID_ANSWER, "query": VALID_ANSWER["query"].replace(" AS id", "")},
            VALID_ANSWER,
        ],
    )

    run_postgresql_query_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        "orders of this customer",
        model_profile=profile,
    )

    [feedback] = retries(received[1])
    assert "primary key as a column named `id`" in feedback


@pytest.mark.django_db(transaction=True)
def test_a_write_is_refused(setup, shop_tables, monkeypatch):
    profile, received = fake_profile(
        monkeypatch,
        [
            {
                **VALID_ANSWER,
                "query": f"DELETE FROM {ORDERS}",
                "parameters": [],
            },
            VALID_ANSWER,
        ],
    )

    run_postgresql_query_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        "remove every order",
        model_profile=profile,
    )

    assert retries(received[1])


@pytest.mark.django_db(transaction=True)
def test_agent_giving_up_raises_generation_failed(setup, shop_tables, monkeypatch):
    invalid = {**VALID_ANSWER, "query": f"SELECT nickname FROM {ORDERS}"}
    profile, received = fake_profile(monkeypatch, [invalid] * 10)

    with pytest.raises(PostgreSQLQueryGenerationFailed):
        run_postgresql_query_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            "every order",
            model_profile=profile,
        )

    # The first answer and three retries.
    assert len(received) == 4


@pytest.mark.django_db(transaction=True)
def test_unknown_table_is_refused_before_the_model_runs(
    setup, shop_tables, monkeypatch
):
    profile, received = fake_profile(monkeypatch, [VALID_ANSWER])

    with pytest.raises(TableNotFound):
        run_postgresql_query_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            "kuma_sql_missing",
            "every order",
            model_profile=profile,
        )

    assert received == []


@pytest.mark.django_db
def test_request_checks_the_data_source(setup, data_fixture):
    other_workspace = data_fixture.create_workspace(user=setup.user)
    with pytest.raises(ServiceFilterTargetDoesNotExist):
        run_postgresql_query_request(
            ToolContext(setup.user, other_workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            "every order",
            model_profile=None,
        )

    stranger = data_fixture.create_user()
    with pytest.raises(PermissionException):
        run_postgresql_query_request(
            ToolContext(stranger, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            "every order",
            model_profile=None,
        )

    rows_data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=setup.page
    )
    with pytest.raises(PostgreSQLQueryNotSupported):
        run_postgresql_query_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            rows_data_source.id,
            ORDERS,
            "every order",
            model_profile=None,
        )


def _idea(title, request="The rows of this table", uses=None):
    return {"title": title, "request": request, "uses": uses or []}


ORDERS_OF_CUSTOMER = _idea(
    "Orders of this customer",
    "The orders whose customer_id is the page parameter id, newest first",
    ["page_parameter.id"],
)
MY_ORDERS = _idea(
    "My orders",
    "The orders of the customer whose email is the logged-in user's email",
    ["user.email"],
)


@pytest.mark.django_db(transaction=True)
def test_ideas_are_written_from_the_page_and_the_tables(
    setup, shop_tables, monkeypatch
):
    profile, received = fake_profile(
        monkeypatch,
        [
            {
                "ideas": [
                    ORDERS_OF_CUSTOMER,
                    # The page has no such parameter.
                    _idea("Orders by slug", uses=["page_parameter.slug"]),
                    # Nobody logs in to this application.
                    MY_ORDERS,
                    _idea("Orders of this customer."),
                    # A path that isn't one, closing the formula it's checked in.
                    _idea(
                        "Sneaky orders",
                        uses=["page_parameter.id') + get('user.email"],
                    ),
                    _idea(""),
                    _idea("Newest orders", "All orders, newest placed_at first"),
                ]
            }
        ],
    )

    result = run_postgresql_query_ideas_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        model_profile=profile,
    )

    assert result == {
        "ideas": [
            ORDERS_OF_CUSTOMER,
            _idea("Newest orders", "All orders, newest placed_at first"),
        ]
    }

    prompt = str(received[0])
    assert "Customer, at /customer/:id" in prompt
    assert "placed_at" in prompt
    assert f'"name": "{CUSTOMERS}"' in prompt
    assert "page_parameter" in prompt
    # The user data is only shared when users can log in.
    assert "is_authenticated" not in prompt
    # Never a row, nor how to connect.
    assert "Secret Customer" not in prompt
    assert "secret@example.com" not in prompt
    assert settings.DATABASES["default"]["PASSWORD"] not in prompt


@pytest.mark.django_db(transaction=True)
def test_ideas_read_the_user_when_users_log_in(
    setup, shop_tables, monkeypatch, data_fixture
):
    data_fixture.create_user_source_with_first_type(application=setup.page.builder)
    profile, received = fake_profile(monkeypatch, [{"ideas": [MY_ORDERS] * 5}])

    result = run_postgresql_query_ideas_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        model_profile=profile,
    )

    assert result == {"ideas": [MY_ORDERS]}
    assert "is_authenticated" in str(received[0])


@pytest.mark.django_db(transaction=True)
def test_at_most_four_ideas_are_kept(setup, shop_tables, monkeypatch):
    ideas = [_idea(f"Idea {number}") for number in range(6)]
    profile, _ = fake_profile(monkeypatch, [{"ideas": ideas}])

    result = run_postgresql_query_ideas_request(
        ToolContext(setup.user, setup.workspace),
        "builder_data_source",
        setup.data_source.id,
        ORDERS,
        model_profile=profile,
    )

    assert [idea["title"] for idea in result["ideas"]] == [
        "Idea 0",
        "Idea 1",
        "Idea 2",
        "Idea 3",
    ]


@pytest.mark.django_db(transaction=True)
def test_kuma_failing_raises_generation_failed(setup, shop_tables, monkeypatch):
    profile, _ = fake_profile(monkeypatch, [{"nothing": True}] * 5)

    with pytest.raises(PostgreSQLQueryGenerationFailed):
        run_postgresql_query_ideas_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            model_profile=profile,
        )


@pytest.mark.django_db
def test_ideas_check_the_data_source(setup, data_fixture):
    other_workspace = data_fixture.create_workspace(user=setup.user)
    with pytest.raises(ServiceFilterTargetDoesNotExist):
        run_postgresql_query_ideas_request(
            ToolContext(setup.user, other_workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            model_profile=None,
        )

    stranger = data_fixture.create_user()
    with pytest.raises(PermissionException):
        run_postgresql_query_ideas_request(
            ToolContext(stranger, setup.workspace),
            "builder_data_source",
            setup.data_source.id,
            ORDERS,
            model_profile=None,
        )

    rows_data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=setup.page
    )
    with pytest.raises(PostgreSQLQueryNotSupported):
        run_postgresql_query_ideas_request(
            ToolContext(setup.user, setup.workspace),
            "builder_data_source",
            rows_data_source.id,
            ORDERS,
            model_profile=None,
        )


@pytest.fixture
def automation_node(data_fixture, setup):
    """A node of a workflow running a PostgreSQL query on the same database."""

    automation = data_fixture.create_automation_application(
        user=setup.user, workspace=setup.workspace
    )
    workflow = data_fixture.create_automation_workflow(
        user=setup.user, automation=automation, name="Order follow-up"
    )
    database = settings.DATABASES["default"]
    integration = data_fixture.create_postgresql_integration(
        user=setup.user,
        application=automation,
        host=database["HOST"],
        port=int(database["PORT"] or 5432),
        database=database["NAME"],
        username=database["USER"],
        password=database["PASSWORD"],
        sslmode=database["OPTIONS"].get("sslmode", "prefer"),
    )
    service = data_fixture.create_service(
        PostgreSQLQueryService, integration=integration
    )
    return data_fixture.create_automation_node(
        user=setup.user, workflow=workflow, service=service, label="Find orders"
    )


@pytest.mark.django_db(transaction=True)
def test_query_of_an_automation_node_is_written(
    setup, shop_tables, automation_node, monkeypatch
):
    answer = {
        **VALID_ANSWER,
        "parameters": [],
        "query": (
            f"SELECT o.order_id AS id, o.total FROM {ORDERS} o ORDER BY o.order_id DESC"
        ),
    }
    profile, received = fake_profile(monkeypatch, [answer])

    result = run_postgresql_query_request(
        ToolContext(setup.user, setup.workspace),
        "automation_node",
        automation_node.id,
        ORDERS,
        "every order",
        model_profile=profile,
    )

    assert result["query"] == answer["query"]
    prompt = str(received[0])
    # The workflow is described instead of a page, with the workflow's rules.
    assert "The node Find orders of the workflow Order follow-up" in prompt
    assert "Add a LIMIT only when the request asks for a number of rows" in prompt
    assert "Baserow pages the rows itself" not in prompt
    assert "page" not in prompt.split("## Where the query is used")[1].split("##")[0]


@pytest.mark.django_db(transaction=True)
def test_ideas_of_an_automation_node_describe_the_workflow(
    setup, shop_tables, automation_node, monkeypatch
):
    profile, received = fake_profile(
        monkeypatch,
        [
            {
                "ideas": [
                    {
                        "title": "Latest orders",
                        "request": "The newest orders",
                        "uses": [],
                    }
                ]
            }
        ],
    )

    result = run_postgresql_query_ideas_request(
        ToolContext(setup.user, setup.workspace),
        "automation_node",
        automation_node.id,
        ORDERS,
        model_profile=profile,
    )

    assert [idea["title"] for idea in result["ideas"]] == ["Latest orders"]
    prompt = str(received[0])
    assert "The node Find orders of the workflow Order follow-up" in prompt
    assert "a step of this workflow would really need" in prompt
    assert "page parameter <name>" not in prompt
