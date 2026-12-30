import json
import random
from typing import Any

import pytest

from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.models import AgentAction
from baserow.contrib.agent.tools.options import list_agent_options
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.integrations.local_baserow.models import (
    LocalBaserowTableServiceFilter,
)
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW, BaserowFormulaObject
from baserow.core.integrations.models import Integration
from baserow.core.tools.errors import ToolInputError

COMPANY = {"formula": "get('tool_input.company')"}
AUTHORIZATION = {"key": "Authorization", "value": "Bearer CANARY"}
HTTP_ACTION = {
    "type": "http_request",
    "name": "find_lead",
    "inputs": [{"name": "company"}],
    "service": {
        "http_method": "GET",
        "url": "https://api.example.com/v1/secret-path",
        "headers": [
            AUTHORIZATION,
            {"key": "X-Company", "value": COMPANY},
        ],
    },
}
HIDDEN_HEADER = {"key": "Authorization", "value": HIDDEN_VALUE}
NEW_KEY = {"key": "Authorization", "value": "Bearer NEW_CANARY"}
OLD, NEW = "https://old.example.com", "https://new.example.com"
ROWS_ACTION = {"type": "local_baserow_list_rows", "name": "find_orders"}


def _http_action(**service: Any) -> dict[str, Any]:
    return {**HTTP_ACTION, "service": {**HTTP_ACTION["service"], **service}}


@pytest.fixture
def key_integration(agent_setup, data_fixture):
    """Creates an HTTP authentication of the Agent for a base URL."""

    def create(base_url: str = "https://api.example.com/v1") -> int:
        return data_fixture.create_http_auth_integration(
            application=agent_setup.agent,
            user=agent_setup.ctx.user,
            base_url=base_url,
            auth_type="header",
            key_name="X-API-Key",
            key="CANARY",
        ).id

    return create


# --- Adding -------------------------------------------------------------------


@pytest.mark.django_db
def test_an_action_is_added_ready_and_asking_first(agent_setup):
    action = agent_setup.add_action(**HTTP_ACTION)

    assert (action["enabled"], action["ask_first"], action["missing"]) == (
        True,
        True,
        {},
    )


@pytest.mark.django_db
def test_an_incomplete_action_stays_off_until_it_is_completed(agent_setup):
    action = agent_setup.add_action("http_request")
    assert action["enabled"] is False
    assert action["missing"] == {"url": "required"}

    result = agent_setup.change_action(
        action, enabled=True, service={"url": "https://api.example.com"}
    )
    assert result["setup"]["actions"][0]["enabled"] is True

    result = agent_setup.change_action(action, service={"url": ""})
    assert result["setup"]["actions"][0]["enabled"] is False
    assert [a["action_id"] for a in result["actions_turned_off"]] == [
        action["action_id"]
    ]


@pytest.mark.django_db
def test_a_starter_input_keeps_its_binding(agent_setup):
    action = agent_setup.add_action(
        inputs=[{"name": "subject"}, {"name": "body"}],
        service={"to_emails": "sales@example.com"},
    )

    assert action["service"]["to_emails"] == "sales@example.com"
    assert action["service"]["subject"] == {"formula": "get('tool_input.subject')"}


@pytest.mark.django_db
@pytest.mark.parametrize("type_name", agent_action_type_registry.get_types())
def test_every_action_type_starts_as_described_and_can_be_sent_back(
    agent_setup, mocker, type_name
):
    service_type = agent_action_type_registry.get(type_name).service_type
    mocker.patch.object(service_type, "is_deactivated", return_value=False)
    [described] = list_agent_options(agent_setup.ctx, [type_name])["described"]
    starter = described["starter"]

    read = agent_setup.add_action(type_name)

    assert (read["description"], read["inputs"]) == (
        starter["description"],
        starter["inputs"],
    )
    assert starter["service"].items() <= read["service"].items()
    sent = {
        name: read[name]
        for name in ("name", "description", "inputs", "integration_id", "service")
    }
    assert agent_setup.change_action(read, **sent)["changed"] is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    "action, message",
    [
        ({"service": {"subject": {"formula": "get('tool_input.nope')"}}}, "nope"),
        ({"type": "local_baserow_list_rows", "integration_id": 1}, "identity"),
        ({"type": "local_baserow_create_row", "service": {"row_id": "1"}}, "row_id"),
    ],
)
def test_an_action_that_cant_be_saved_is_refused(agent_setup, action, message):
    with pytest.raises(ToolInputError, match=message):
        agent_setup.add_action(**action)

    assert agent_setup.read()["actions"] == []


@pytest.mark.django_db
def test_an_action_only_uses_an_integration_of_its_agent_and_type(
    agent_setup, data_fixture, key_integration
):
    elsewhere = data_fixture.create_smtp_integration(user=data_fixture.create_user())
    action = agent_setup.add_action()

    for integration_id in (elsewhere.id, key_integration()):
        with pytest.raises(ToolInputError):
            agent_setup.change_action(action, integration_id=integration_id)

    assert agent_setup.read()["actions"][0]["integration_id"] is None


# --- Changing -----------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change", [{"description": "New"}, {"service": {"body_type": "html"}}]
)
def test_a_changed_action_asks_first_again(agent_setup, change):
    action = agent_setup.add_free_action()

    result = agent_setup.apply(update_actions=[{"action_id": action.id, **change}])

    action.refresh_from_db()
    assert action.ask_first is True
    assert any("asks first" in item for item in result["revert"]["cannot_undo"])


@pytest.mark.django_db
def test_an_action_sent_back_as_it_was_read_keeps_not_asking(agent_setup):
    action = agent_setup.add_free_action()
    [read] = agent_setup.read()["actions"]

    result = agent_setup.change_action(read, service=read["service"], enabled=False)

    action.refresh_from_db()
    assert (result["changed"], action.ask_first) == (False, False)


@pytest.mark.django_db
def test_an_input_keeps_its_formulas_until_it_is_removed(agent_setup):
    reads_company = {"key": "X-Company", "value": COMPANY}
    action = agent_setup.add_action(**_http_action(headers=[reads_company]))
    [stored] = AgentAction.objects.get().inputs

    agent_setup.change_action(action, inputs=[{"name": "company", "type": "number"}])
    assert AgentAction.objects.get().inputs == [{**stored, "type": "number"}]

    firm = [{"name": "firm"}]
    with pytest.raises(ToolInputError, match=r"company.*headers\.0\.value"):
        agent_setup.change_action(action, inputs=firm)

    reads_firm = {"key": "X-Company", "value": {"formula": "get('tool_input.firm')"}}
    result = agent_setup.change_action(
        action, inputs=firm, service={"headers": [reads_firm]}
    )
    assert result["setup"]["actions"][0]["missing"] == {}

    agent_setup.apply(**result["revert"]["setup"])
    [reverted] = agent_setup.read()["actions"]
    assert reverted["service"]["headers"] == action["service"]["headers"]


@pytest.mark.django_db
def test_a_change_brings_an_action_back_when_it_is_reverted(agent_setup):
    before = agent_setup.add_action(**HTTP_ACTION)

    result = agent_setup.change_action(
        before, description="New", enabled=False, service={"timeout": 5}
    )

    assert result["revert"]["cannot_undo"] == []
    agent_setup.apply(**result["revert"]["setup"])
    assert agent_setup.read()["actions"] == [before]


@pytest.mark.django_db
def test_a_revert_gives_a_name_back_that_another_action_took(agent_setup):
    first, second = (agent_setup.add_action(name=name) for name in ("mail", "post"))

    result = agent_setup.apply(
        update_actions=[
            {"action_id": first["action_id"], "name": "old_mail"},
            {"action_id": second["action_id"], "name": "mail"},
        ],
        add_actions=[{"type": "smtp_email", "name": "post"}],
    )

    agent_setup.apply(**result["revert"]["setup"])
    assert agent_setup.read()["actions"] == [first, second]


@pytest.mark.django_db
def test_a_refusal_names_the_action_it_is_about(agent_setup):
    first, second = (agent_setup.add_action(name=name) for name in ("mail", "post"))

    with pytest.raises(ToolInputError, match='action "post".*already exists'):
        agent_setup.apply(
            update_actions=[
                {"action_id": first["action_id"], "description": "New"},
                {"action_id": second["action_id"], "name": "mail"},
            ]
        )


# --- Hidden values ------------------------------------------------------------


@pytest.mark.django_db
def test_fixed_values_are_hidden_and_kept_when_sent_back(agent_setup):
    read = agent_setup.add_action(**HTTP_ACTION)
    assert "CANARY" not in json.dumps(read) and "secret-path" not in json.dumps(read)
    assert read["service"]["url"] == f"https://api.example.com/{HIDDEN_VALUE}"

    headers = [*read["service"]["headers"], {"key": "X-New", "value": "1"}]
    result = agent_setup.change_action(read, service={"headers": headers})

    assert "CANARY" not in json.dumps(result)
    stored = [row.value["formula"] for row in agent_setup.http_headers()]
    assert stored[0] == "'Bearer CANARY'" and stored[2] == "'1'"


@pytest.mark.django_db
def test_every_list_with_hidden_values_can_be_sent_back(agent_setup):
    rows = [{"key": "key", "value": "CANARY"}, {"key": "company", "value": COMPANY}]
    lists = {name: rows for name in ("headers", "query_params", "form_data")}
    read = agent_setup.add_action(**_http_action(**lists, body_type="form"))
    assert "CANARY" not in json.dumps(read)

    result = agent_setup.change_action(read, service=read["service"])

    assert result["changed"] is False


@pytest.mark.django_db
def test_an_error_about_a_kept_hidden_value_only_names_where_it_is(agent_setup):
    action = agent_setup.add_action(**HTTP_ACTION)
    [header, _] = agent_setup.http_headers()
    header.value = BaserowFormulaObject.create("get('CANARY.x')")
    header.save()
    headers = [*action["service"]["headers"], {"key": "X-New", "value": "1"}]

    with pytest.raises(ToolInputError, match=r"headers\.0\.value") as error:
        agent_setup.change_action(action, service={"headers": headers})

    assert "CANARY" not in f"{error.value} {error.value.hint}"


@pytest.mark.django_db
def test_a_replaced_hidden_value_is_a_change_that_cant_be_undone(agent_setup):
    action = agent_setup.add_action(**HTTP_ACTION)
    mixed = {"formula": "concat('NEW_CANARY', get('tool_input.firm'))"}
    headers = [{"key": "Authorization", "value": mixed}]

    result = agent_setup.change_action(
        action,
        inputs=[{"name": "firm"}],
        service={"headers": headers, "url": "https://api.example.com/v2/CANARY"},
    )

    assert "CANARY" not in json.dumps(result)
    assert result["changed"] is True
    [reverted] = result["revert"]["setup"]["update_actions"]
    assert "service" not in reverted
    lost = " ".join(result["revert"]["cannot_undo"])
    assert "old headers" in lost and "old url" in lost


# --- The host rule ------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "service",
    [
        {"url": "https://evil.example.com/"},
        # Accepting the stored address would confirm a guess of its hidden path.
        {"url": HTTP_ACTION["service"]["url"]},
        {
            "headers": [
                HIDDEN_HEADER,
                {"key": "X-Company", "value": COMPANY},
                {"key": "Host", "value": "evil.example.com"},
            ]
        },
    ],
)
def test_a_hidden_value_never_goes_to_another_server(agent_setup, service):
    action = agent_setup.add_action(**HTTP_ACTION)

    with pytest.raises(ToolInputError, match="another address") as error:
        agent_setup.change_action(action, service=service)

    assert "CANARY" not in f"{error.value} {error.value.hint}"
    assert agent_setup.read()["actions"] == [action]


@pytest.mark.django_db
def test_the_server_can_change_once_no_hidden_value_is_kept(agent_setup):
    action = agent_setup.add_action(**HTTP_ACTION)
    move = {"url": "https://other.example.com/"}

    result = agent_setup.change_action(action, service={**move, "headers": []})

    assert result["setup"]["actions"][0]["service"]["url"] == move["url"]


@pytest.mark.django_db
def test_a_body_that_isnt_sent_now_is_kept_on_its_server_too(agent_setup):
    service = {"body_type": "json", "body_content": "CANARY", "headers": []}
    action = agent_setup.add_action(**_http_action(**service))
    agent_setup.change_action(action, service={"body_type": "none"})

    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.change_action(action, service={"url": "https://evil.example.com"})


@pytest.mark.django_db
def test_an_integration_isnt_swapped_under_a_hidden_value(agent_setup, key_integration):
    action = agent_setup.add_action(
        **_http_action(url="/orders"), integration_id=key_integration()
    )
    change = {"integration_id": key_integration("https://other.example.com")}

    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.change_action(action, **change)

    resent = {"url": "/orders", "headers": []}
    agent_setup.change_action(action, **change, service=resent)


@pytest.mark.django_db
def test_an_input_of_an_address_keeps_its_type_under_a_hidden_value(agent_setup):
    order = {"name": "order", "type": "number"}
    company = {"name": "company"}
    url = {"formula": "concat('https://api.example.com/', get('tool_input.order'))"}
    action = agent_setup.add_action(
        **{**_http_action(url=url), "inputs": [order, company]}
    )

    # A text could hold "../" and leave the fixed part of the path.
    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.change_action(action, inputs=[{**order, "type": "string"}, company])

    agent_setup.change_action(action, inputs=[order, {**company, "type": "email"}])


@pytest.mark.django_db
def test_an_action_can_change_while_its_integration_is_in_the_trash(
    agent_setup, key_integration
):
    action = agent_setup.add_action(
        **_http_action(url="/orders"), integration_id=key_integration()
    )
    Integration.objects.update(trashed=True)

    result = agent_setup.change_action(action, name="renamed")

    assert result["setup"]["actions"][0]["name"] == "renamed"


@pytest.mark.django_db
def test_the_key_of_an_integration_isnt_added_to_a_call_for_another_site(
    agent_setup, key_integration
):
    host = {"headers": [{"key": "x_forwarded-HOST", "value": COMPANY}]}
    integration = {"integration_id": key_integration()}

    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.add_action(**_http_action(url="/orders", **host), **integration)

    action = agent_setup.add_action(**_http_action(url="", headers=[]), **integration)
    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.change_action(action, service=host)

    action = agent_setup.add_action(
        **{**_http_action(url="", **host), "name": "rerouted"}
    )
    with pytest.raises(ToolInputError, match="another address"):
        agent_setup.change_action(action, **integration)


@pytest.mark.django_db
def test_an_integration_lets_the_path_of_an_address_change(
    agent_setup, key_integration
):
    action = agent_setup.add_action(
        **_http_action(url="", headers=[]), integration_id=key_integration()
    )

    for url in ("/orders", {"formula": "concat('/orders/', today())"}, "/leads", ""):
        result = agent_setup.change_action(action, service={"url": url})
        assert result["setup"]["actions"][0]["missing"] == action["missing"]


# --- Tables -------------------------------------------------------------------


@pytest.fixture
def rows_action(agent_setup, orders) -> dict[str, Any]:
    """An action that lists the orders in a group of filters, sorted by name."""

    return agent_setup.add_action(
        **ROWS_ACTION,
        service={
            "table_id": orders.table.id,
            "filter_groups": [{"id": "new", "filter_type": "OR"}],
            "filters": [
                {
                    "field": orders.name.id,
                    "type": "equal",
                    "value": "it's",
                    "group": "new",
                }
            ],
            "sortings": [{"field": orders.name.id, "order_by": "DESC"}],
        },
    )


@pytest.mark.django_db
def test_the_lists_of_a_new_action_are_saved(rows_action, orders):
    service = rows_action["service"]
    [group] = service["filter_groups"]

    assert rows_action["enabled"] is True
    assert [f["group"] for f in service["filters"]] == [group["id"]]
    assert [s["field"] for s in service["sortings"]] == [orders.name.id]
    stored = LocalBaserowTableServiceFilter.objects.get()
    assert stored.value == BaserowFormulaObject.create("it's", BASEROW_FORMULA_MODE_RAW)


@pytest.mark.django_db
def test_filters_sent_back_with_a_new_one_are_saved(agent_setup, orders, rows_action):
    before = rows_action["service"]
    [group] = before["filter_groups"]
    assert agent_setup.change_action(rows_action, service=before)["changed"] is False

    nested = {"id": "new", "filter_type": "AND", "parent_group": group["id"]}
    reads_input = {
        "field": orders.name.id,
        "type": "contains",
        "value": COMPANY,
        "group": "new",
    }
    result = agent_setup.change_action(
        rows_action,
        inputs=[*rows_action["inputs"], {"name": "company"}],
        service={
            "filters": [*before["filters"], reads_input],
            "filter_groups": [group, nested],
        },
    )

    after = result["setup"]["actions"][0]["service"]
    new_id = after["filter_groups"][1]["id"]
    assert after == {
        **before,
        "filters": [*before["filters"], {**reads_input, "group": new_id}],
        "filter_groups": [group, {**nested, "id": new_id}],
    }


@pytest.mark.django_db
def test_the_values_of_a_new_row_are_saved(agent_setup, orders):
    mapping = {"field_id": orders.name.id, "enabled": True, "value": COMPANY}

    action = agent_setup.add_action(
        "local_baserow_create_row",
        inputs=[{"name": "company"}],
        service={"table_id": orders.table.id, "field_mappings": [mapping]},
    )

    assert action["service"]["field_mappings"] == [mapping]


@pytest.mark.django_db
def test_a_table_value_that_cant_be_used_is_refused(
    agent_setup, orders, rows_action, data_fixture
):
    elsewhere = data_fixture.create_text_field(user=orders.user)
    gone = data_fixture.create_text_field(table=orders.table)
    amount = data_fixture.create_number_field(table=orders.table)
    FieldHandler().delete_field(orders.user, gone)
    count = data_fixture.create_formula_field(table=orders.table, formula="1")
    name = orders.name.id
    group = rows_action["service"]["filter_groups"][0]["id"]

    def filters(field: int, type: str = "equal", value: Any = "1", **row: Any) -> dict:
        return {"filters": [{"field": field, "type": type, "value": value, **row}]}

    refused = [
        (filters(name, "nope"), "Compatible types: .*contains"),
        (filters(amount.id, "higher_than", "many"), "not a number"),
        (filters(elsewhere.id), "exist in the table"),
        (filters(gone.id), "Send an existing field"),
        (filters(name, group="99"), "filter_groups"),
        (
            {"filter_groups": [{"id": group, "parent_group": "99"}]},
            "filter_groups",
        ),
        ({"sortings": [{"field": elsewhere.id}]}, "exist in the table"),
    ]
    for service, message in refused:
        with pytest.raises(ToolInputError, match=message):
            agent_setup.change_action(rows_action, service=service)

    create = {"type": "local_baserow_create_row", "name": "add_order"}
    for field, message in ((elsewhere, "exist in the table"), (count, "written")):
        mapping = {"field_id": field.id, "enabled": True, "value": "1"}
        service = {"table_id": orders.table.id, "field_mappings": [mapping]}
        with pytest.raises(ToolInputError, match=message):
            agent_setup.add_action(**create, service=service)
    with pytest.raises(ToolInputError, match="table_id"):
        agent_setup.add_action(**ROWS_ACTION, service=filters(name))
    assert agent_setup.read()["actions"] == [rows_action]


@pytest.mark.django_db
@pytest.mark.parametrize("aggregation_type", ["distribution", "min_date"])
def test_an_aggregation_must_fit_its_field(agent_setup, orders, aggregation_type):
    service = {"table_id": orders.table.id, "field_id": orders.name.id}
    action = agent_setup.add_action(
        "local_baserow_aggregate_rows",
        service={**service, "aggregation_type": "unique_count"},
    )

    refusal = f"'{aggregation_type}' can't be used.*unique_count"
    with pytest.raises(ToolInputError, match=refusal):
        agent_setup.change_action(
            action, service={"aggregation_type": aggregation_type}
        )


@pytest.mark.django_db
def test_another_table_drops_what_belonged_to_the_old_one(
    agent_setup, orders, rows_action, data_fixture
):
    table = data_fixture.create_database_table(database=orders.table.database)
    field = data_fixture.create_text_field(table=table, primary=True)
    filters = [{"field": field.id, "type": "equal", "value": "1", "group": None}]

    result = agent_setup.change_action(
        rows_action, service={"table_id": table.id, "filters": filters}
    )

    [after] = result["setup"]["actions"]
    assert after["service"]["filters"] == filters
    assert after["service"]["filter_groups"] == after["service"]["sortings"] == []
    agent_setup.apply(**result["revert"]["setup"])
    [reverted] = agent_setup.read()["actions"]
    assert reverted["service"]["sortings"] == rows_action["service"]["sortings"]
    assert reverted["service"]["filters"][0]["value"] == "it's"


@pytest.mark.django_db
def test_a_new_table_drops_the_values_written_to_the_old_one(
    agent_setup, orders, data_fixture
):
    mapping = {"field_id": orders.name.id, "enabled": True, "value": "1"}
    action = agent_setup.add_action(
        "local_baserow_create_row",
        service={"table_id": orders.table.id, "field_mappings": [mapping]},
    )
    table = data_fixture.create_database_table(database=orders.table.database)

    result = agent_setup.change_action(action, service={"table_id": table.id})

    assert result["setup"]["actions"][0]["service"]["field_mappings"] == []


@pytest.mark.django_db
def test_changing_one_written_field_keeps_the_others(agent_setup, orders, data_fixture):
    fields = [data_fixture.create_text_field(table=orders.table) for _ in range(15)]
    sent = []
    for number in range(3):
        mappings = [
            {"field_id": field.id, "enabled": True, "value": f"old {field.id}"}
            for field in random.Random(number).sample(fields, len(fields))
        ]
        sent.append(mappings)
        agent_setup.add_action(
            "local_baserow_update_row",
            name=f"update_{number}",
            service={"table_id": orders.table.id, "field_mappings": mappings},
        )

    def read_mappings() -> list[list[dict[str, Any]]]:
        actions = agent_setup.read()["actions"]
        return [action["service"]["field_mappings"] for action in actions]

    # Which mapping is kept goes by position, so every read needs the same order.
    assert read_mappings() == sent
    for action, mappings in zip(agent_setup.read()["actions"], sent, strict=True):
        mappings[0] = {**mappings[0], "value": "new"}
        agent_setup.change_action(action, service={"field_mappings": mappings})
        assert read_mappings() == sent


# --- Unattended ---------------------------------------------------------------


@pytest.mark.django_db
def test_only_an_action_that_changes_data_unasked_keeps_instructions_as_they_are(
    agent_setup, orders
):
    agent_setup.add_action(**ROWS_ACTION, service={"table_id": orders.table.id})
    agent_setup.add_live_trigger(interval="DAY")
    agent_setup.apply(instructions="Read the orders.")

    action = agent_setup.add_free_action()
    AgentAction.objects.filter(id=action.id).update(enabled=True)
    with pytest.raises(ToolInputError, match="change its instructions"):
        agent_setup.apply(instructions="Email everyone.")
    agent_setup.apply(reasoning_effort="low", suggested_messages=["Any news?"])
    agent_setup.apply(
        instructions="Email everyone.",
        update_actions=[{"action_id": action.id, "description": "New"}],
    )
