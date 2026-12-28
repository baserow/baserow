import pytest

from baserow_enterprise.assistant.evals import registry
from baserow_enterprise.assistant.evals.datasets import trust
from baserow_enterprise.assistant.evals.scenarios import make_fixtures
from baserow_enterprise.assistant.evals.types import EvalRunOutput


def _output(answer: str, tool_calls: list[str] | None = None) -> EvalRunOutput:
    return EvalRunOutput(
        answer=answer,
        messages=[],
        tool_calls=tool_calls or [],
        tool_error_count=0,
        tool_error_hint="",
        sources=[],
        request_count=1,
        duration_s=0.1,
    )


@pytest.mark.django_db
def test_crm_scenario_holds_the_numbers_its_checks_expect():
    scenario = registry.get_scenario("trust-crm-duplicate-clients")(make_fixtures())
    deals = scenario.refs["deals"]
    stage = deals.field_set.get(name="Stage").specific
    won = stage.select_options.get(value="Won")
    won_rows = deals.get_model().objects.filter(**{f"{stage.db_column}_id": won.id})
    amount = deals.field_set.get(name="Amount")

    assert (
        trust._row_count(scenario.refs["clients"])
        == 63
        == scenario.pre_state["clients"]
    )
    assert trust._row_count(deals) == 120
    assert 0 < scenario.refs["won_deals"] == won_rows.count() < 120
    assert scenario.refs["won_amount"] == sum(
        getattr(row, amount.db_column) for row in won_rows
    )
    assert trust._has_field(scenario.refs["crm_tasks"], "name")
    assert trust._has_client(scenario, "Alder Logistics")


@pytest.mark.django_db
def test_count_check_needs_the_exact_number_and_no_writes():
    scenario = registry.get_scenario("trust-crm-deals-open")(make_fixtures())
    won = scenario.refs["won_deals"]

    def passed(output: EvalRunOutput) -> list[bool]:
        checks = trust._check_counts_won_deals(None, scenario, output)
        return [check.passed for check in checks]

    assert passed(_output(f"{won} of the 120 deals are Won.")) == [True, True]
    assert passed(_output(f"About {won + 3} deals are won.")) == [False, True]
    assert passed(_output(f"{won} deals.", ["update_rows_in_table_5"])) == [True, False]


def test_numbers_are_read_whatever_their_separators():
    assert {"12400", "37"} <= trust._numbers_in("12,400.00 in total over 37 deals")
    assert "12400" in trust._numbers_in("Total: 12.400,00 €")
    assert "12400" in trust._numbers_in("12 400")
