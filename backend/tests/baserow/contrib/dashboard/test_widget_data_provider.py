from contextlib import nullcontext

from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone

import pytest

from baserow.contrib.dashboard.application_types import DashboardApplicationType
from baserow.contrib.dashboard.data_providers import WidgetDataProviderType
from baserow.contrib.dashboard.data_sources.dispatch_context import (
    DashboardDispatchContext,
)
from baserow.contrib.dashboard.data_sources.handler import DashboardDataSourceHandler
from baserow.contrib.dashboard.widgets.models import (
    DateFilterWidget,
    SummaryWidget,
    TextFilterWidget,
)
from baserow.contrib.database.rows.handler import RowHandler
from baserow.core.cache import local_cache
from baserow.core.deferred_callbacks import deferred_callback_context
from baserow.core.formula import BaserowFormulaObject, resolve_formula
from baserow.core.formula.exceptions import InvalidFormulaContext
from baserow.core.formula.parser.exceptions import BaserowFormulaSyntaxError
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.registries import ImportExportConfig
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.trash.handler import TrashHandler


@pytest.fixture
def filter_dashboard(data_fixture):
    """Create distinguishable groups so clearing a filter changes the aggregate."""
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    name = data_fixture.create_text_field(table=table)
    amount = data_fixture.create_number_field(table=table)
    RowHandler().create_rows(
        user,
        table,
        [
            {name.db_column: "Alpha", amount.db_column: 10},
            {name.db_column: "Beta", amount.db_column: 20},
            {name.db_column: " ", amount.db_column: 40},
        ],
    )
    dashboard = data_fixture.create_dashboard_application(
        workspace=workspace, public=True
    )
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user, application=dashboard
    )
    service = data_fixture.create_local_baserow_aggregate_rows_service(
        integration=integration, table=table, field=amount, aggregation_type="sum"
    )
    source = data_fixture.create_dashboard_local_baserow_aggregate_rows_data_source(
        dashboard=dashboard, service=service
    )
    widget = TextFilterWidget.objects.create(
        dashboard=dashboard,
        title="Search",
        default_value="Alpha",
        grid_width=2,
        grid_height=2,
    )
    target = SummaryWidget.objects.create(
        dashboard=dashboard,
        title="Total",
        data_source=source,
        grid_x=2,
        grid_width=2,
        grid_height=4,
    )
    widget.target_filters = [
        {
            "target_widget_id": target.id,
            "group": {
                "filter_type": "AND",
                "filter_groups": [],
                "filters": [
                    {
                        "field": name.id,
                        "type": "equal",
                        "value": BaserowFormulaObject.create(
                            f"get('widget_data.{widget.id}')"
                        ),
                    }
                ],
            },
            "empty_behavior": "apply_nothing",
        }
    ]
    widget.save()
    condition = widget.target_filters[0]["group"]["filters"][0]
    return user, token, dashboard, source, widget, condition


@pytest.mark.django_db
@pytest.mark.parametrize("public", [False, True])
@pytest.mark.parametrize("value,enabled_result", [("Alpha", "10"), ("", "20")])
def test_disable_target_preserves_conditions(
    api_client, filter_dashboard, public, value, enabled_result
):
    from copy import deepcopy

    _, token, dashboard, source, widget, _ = filter_dashboard
    link = widget.target_filters[0]
    link["empty_behavior"] = "apply_alternative"
    link["alternative_group"] = deepcopy(link["group"])
    link["alternative_group"]["filters"][0]["value"] = BaserowFormulaObject.create(
        "Beta", mode="raw"
    )
    original = deepcopy(link)
    dispatch_url = reverse(
        "api:dashboard:public:data_source_dispatch"
        if public
        else "api:dashboard:data_sources:dispatch",
        kwargs={"slug": dashboard.slug, "data_source_id": source.id}
        if public
        else {"data_source_id": source.id},
    )
    for enabled, expected in [(False, "70"), (True, enabled_result)]:
        link["enabled"] = enabled
        response = api_client.patch(
            reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id}),
            {"type": "text_filter", "target_filters": [link]},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == 200, response.json()
        widget.refresh_from_db()
        assert widget.target_filters == [{**original, "enabled": enabled}]
        response = api_client.post(
            dispatch_url,
            {"widget_data": {str(widget.id): value}},
            format="json",
            **({} if public else {"HTTP_AUTHORIZATION": f"JWT {token}"}),
        )
        assert response.status_code == 200, response.json()
        assert response.json()["result"] == expected
        assert response.json().get("_is_filtered", False) is enabled


@pytest.mark.django_db
@pytest.mark.parametrize("public", [False, True])
def test_dispatch_number_input_to_a_number_comparison(
    api_client, filter_dashboard, public
):
    _, token, dashboard, source, widget, condition = filter_dashboard
    condition.update(field=source.service.specific.field_id, type="higher_than")
    widget.input_format = "number"
    widget.default_value = "30"
    widget.save()
    if public:
        url = reverse(
            "api:dashboard:public:data_source_dispatch",
            kwargs={"slug": dashboard.slug, "data_source_id": source.id},
        )
        headers = {}
    else:
        url = reverse(
            "api:dashboard:data_sources:dispatch", kwargs={"data_source_id": source.id}
        )
        headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}

    for value, expected in [(None, "40"), ("20,5", "40"), ("0", "70"), ("", "70")]:
        data = {"widget_data": {str(widget.id): value}} if value is not None else {}
        response = api_client.post(url, data, format="json", **headers)
        assert response.status_code == 200, response.json()
        assert response.json()["result"] == expected
        assert response.json().get("_is_filtered", False) is (value != "")

    response = api_client.post(
        url, {"widget_data": {str(widget.id): "abc"}}, format="json", **headers
    )
    assert response.status_code == 400, response.json()
    if public:
        assert response.json() == {
            "error": "ERROR_INVALID_DASHBOARD_FILTER_VALUE",
            "detail": "Enter a valid number.",
        }


@pytest.mark.django_db
@pytest.mark.parametrize("mode", ["input", "dropdown"])
@pytest.mark.parametrize(
    "public,password", [(False, False), (True, False), (True, True)]
)
def test_dispatch_widget_values(api_client, filter_dashboard, public, password, mode):
    """Defaults and explicit empties work through each authenticated dispatch surface."""
    _, token, dashboard, source, widget, _ = filter_dashboard
    widget.mode = mode
    widget.options = "Alpha, Beta"
    widget.save()
    if public:
        url = reverse(
            "api:dashboard:public:data_source_dispatch",
            kwargs={"slug": dashboard.slug, "data_source_id": source.id},
        )
        headers = {}
        if password:
            dashboard.set_password("test-password")
            dashboard.save()
            assert api_client.post(url, {}, format="json").status_code == 401
            auth = api_client.post(
                reverse("api:dashboard:public:auth", kwargs={"slug": dashboard.slug}),
                {"password": "test-password"},
                format="json",
            )
            headers = {
                "HTTP_BASEROW_DASHBOARD_AUTHORIZATION": f"JWT {auth.json()['access_token']}"
            }
    else:
        url = reverse(
            "api:dashboard:data_sources:dispatch", kwargs={"data_source_id": source.id}
        )
        headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    for payload, expected in [
        ({}, "10"),
        ({"widget_data": {str(widget.id): "Beta"}}, "20"),
        ({"widget_data": {str(widget.id): ""}}, "70"),
        ({"widget_data": {str(widget.id): " "}}, "70"),
    ]:
        response = api_client.post(url, payload, format="json", **headers)
        assert response.status_code == 200, response.json()
        assert response.json() == {
            "result": expected,
            **(
                {"_is_filtered": True}
                if payload.get("widget_data", {}).get(str(widget.id), "Alpha") != ""
                else {}
            ),
        }
    widget.refresh_from_db()
    assert widget.default_value == "Alpha"


@pytest.mark.django_db
@pytest.mark.parametrize("public", [False, True])
@pytest.mark.parametrize("operator", ["equal", "not_equal"])
def test_multiple_dropdown_matches_individual_values(
    api_client, filter_dashboard, public, operator
):
    user, token, dashboard, source, widget, condition = filter_dashboard
    service = source.service.specific
    # A literal comma in a value must not be confused with multiple selections.
    RowHandler().create_row(
        user,
        service.table,
        {f"field_{condition['field']}": "Alpha,Beta", service.field.db_column: 80},
    )
    widget.mode = "dropdown"
    widget.multiple = True
    condition["type"] = operator
    widget.save()
    url = reverse(
        "api:dashboard:public:data_source_dispatch"
        if public
        else "api:dashboard:data_sources:dispatch",
        kwargs={"slug": dashboard.slug, "data_source_id": source.id}
        if public
        else {"data_source_id": source.id},
    )
    headers = {} if public else {"HTTP_AUTHORIZATION": f"JWT {token}"}
    for values, matching in [
        (["Alpha", "Beta"], 30),
        (["Alpha", "Beta", "Alpha"], 30),
        (["Alpha"], 10),
        (["Alpha,Beta"], 80),
        (["Missing"], 0),
        ([], 150),
    ]:
        expected = matching if operator == "equal" or not values else 150 - matching
        response = api_client.post(
            url, {"widget_data": {str(widget.id): values}}, format="json", **headers
        )
        assert response.status_code == 200, response.json()
        assert response.json() == {
            "result": str(expected) if expected else None,
            **({"_is_filtered": True} if values else {}),
        }

    # An explicit formula that joins values still requests a scalar comparison.
    widget.target_filters[0]["group"]["filters"][0]["value"] = (
        BaserowFormulaObject.create(f"join(get('widget_data.{widget.id}'), ',')")
    )
    widget.save()
    response = api_client.post(
        url,
        {"widget_data": {str(widget.id): ["Alpha", "Beta"]}},
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    assert response.json() == {
        "result": "80" if operator == "equal" else "70",
        "_is_filtered": True,
    }


@pytest.mark.django_db
def test_multiple_dropdown_preserves_other_conditions(data_fixture, filter_dashboard):
    _, _, dashboard, source, widget, condition = filter_dashboard
    service = source.service.specific
    widget.mode = "dropdown"
    widget.multiple = True
    group = widget.target_filters[0]["group"]
    group["filter_groups"] = [
        {"id": "countries", "parent_group": None, "filter_type": "AND"}
    ]
    condition["group"] = "countries"
    widget.save()
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=service.field,
        type="higher_than",
        value=BaserowFormulaObject.create("15", mode="raw"),
    )
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={"widget_data": {str(widget.id): ["Alpha", "Beta"]}},
    )
    assert DashboardDataSourceHandler().dispatch_data_source(source, context) == {
        "result": "20",
        "_is_filtered": True,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("public", [False, True])
def test_multiple_dropdown_exposes_lists_and_empty_policy(
    api_client, filter_dashboard, public
):
    from baserow.contrib.dashboard.formula_importer import import_formula

    _, token, dashboard, source, widget, condition = filter_dashboard
    widget.mode = "dropdown"
    widget.multiple = True
    # The configured formula explicitly selects a value, as in the Builder.
    condition["value"] = BaserowFormulaObject.create(
        f"get('widget_data.{widget.id}.0')"
    )
    widget.save()
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={
            "widget_data": {str(widget.id): ["Beta", "Alpha"]},
        },
    )
    assert context[f"widget_data.{widget.id}"] == ["Beta", "Alpha"]
    assert context[f"widget_data.{widget.id}.*"] == ["Beta", "Alpha"]
    assert context[f"widget_data.{widget.id}.1"] == "Alpha"
    assert (
        import_formula(condition["value"], {"dashboard_widgets": {widget.id: 123}})[
            "formula"
        ]
        == "get('widget_data.123.0')"
    )
    url = reverse(
        "api:dashboard:public:data_source_dispatch"
        if public
        else "api:dashboard:data_sources:dispatch",
        kwargs={"slug": dashboard.slug, "data_source_id": source.id}
        if public
        else {"data_source_id": source.id},
    )
    headers = {} if public else {"HTTP_AUTHORIZATION": f"JWT {token}"}
    for payload, expected in [
        ({}, "10"),
        ({"widget_data": {str(widget.id): ["Beta", "Alpha"]}}, "20"),
        ({"widget_data": {str(widget.id): []}}, "70"),
    ]:
        response = api_client.post(url, payload, format="json", **headers)
        assert response.status_code == 200, response.json()
        assert response.json() == {
            "result": expected,
            **(
                {"_is_filtered": True}
                if payload.get("widget_data", {}).get(str(widget.id), ["Alpha"]) != []
                else {}
            ),
        }
    # A single value from a page predating the switch to multiple is kept.
    assert api_client.post(
        url, {"widget_data": {str(widget.id): "Beta"}}, format="json", **headers
    ).json() == {"result": "20", "_is_filtered": True}
    for value in [[1], [None], [["Beta"]], ["Beta"] * 101]:
        assert (
            api_client.post(
                url, {"widget_data": {str(widget.id): value}}, format="json", **headers
            ).status_code
            == 400
        )
    widget.target_filters[0]["empty_behavior"] = "apply_alternative"
    widget.target_filters[0]["alternative_group"] = {
        "filters": [
            {**condition, "value": BaserowFormulaObject.create("Beta", mode="raw")}
        ],
        "filter_groups": [],
        "filter_type": "AND",
    }
    widget.save()
    assert api_client.post(
        url, {"widget_data": {str(widget.id): []}}, format="json", **headers
    ).json() == {"result": "20", "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value",
    [
        None,
        [],
        "bad",
        {"x": "value"},
        {"{widget}": 123},
        {"{widget}": None},
        {"{widget}": [1, 2]},
        {"{widget}": "x" * 1001},
        {"01": "value"},
    ],
)
def test_invalid_widget_payload(api_client, filter_dashboard, value):
    _, token, _, source, widget, _ = filter_dashboard
    if isinstance(value, dict):
        value = {
            key.replace("{widget}", str(widget.id)): item for key, item in value.items()
        }
    response = api_client.post(
        reverse(
            "api:dashboard:data_sources:dispatch", kwargs={"data_source_id": source.id}
        ),
        {"widget_data": value},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 400, response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("public", [False, True])
def test_dispatch_tolerates_values_from_an_outdated_page(
    api_client, filter_dashboard, public
):
    """A deleted filter or a changed selection mode must not break the dashboard."""

    _, token, dashboard, source, widget, _ = filter_dashboard
    deleted = TextFilterWidget.objects.create(dashboard=dashboard, title="Gone")
    deleted_id = deleted.id
    deleted.delete()
    url, headers = (
        (
            reverse(
                "api:dashboard:public:data_source_dispatch",
                kwargs={"slug": dashboard.slug, "data_source_id": source.id},
            ),
            {},
        )
        if public
        else (
            reverse(
                "api:dashboard:data_sources:dispatch",
                kwargs={"data_source_id": source.id},
            ),
            {"HTTP_AUTHORIZATION": f"JWT {token}"},
        )
    )
    payload = {str(widget.id): "Beta", str(deleted_id): "anything", "999999": "x"}
    response = api_client.post(url, {"widget_data": payload}, format="json", **headers)
    assert response.status_code == 200, response.json()
    assert response.json()["result"] == "20"

    # The page still sends a single value after the filter became multiple.
    widget.mode = "dropdown"
    widget.multiple = True
    widget.default_value = []
    widget.save()
    response = api_client.post(
        url, {"widget_data": {str(widget.id): "Beta"}}, format="json", **headers
    )
    assert response.status_code == 200, response.json()
    assert response.json()["result"] == "20"

    # And a one-item list after it became single again.
    widget.multiple = False
    widget.default_value = ""
    widget.save()
    response = api_client.post(
        url, {"widget_data": {str(widget.id): ["Beta"]}}, format="json", **headers
    )
    assert response.status_code == 200, response.json()
    assert response.json()["result"] == "20"

    # With several values selected, only the first one can still apply.
    response = api_client.post(
        url,
        {"widget_data": {str(widget.id): ["Beta", "Alpha"]}},
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    assert response.json()["result"] == "20"


@pytest.mark.django_db
def test_provider_resolves_all_types_and_rejects_foreign_deleted_widgets(
    data_fixture, filter_dashboard
):
    _, _, dashboard, _, widget, _ = filter_dashboard
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    assert context[f"widget_data.{widget.id}"] == "Alpha"
    foreign = TextFilterWidget.objects.create(
        dashboard=data_fixture.create_dashboard_application()
    )
    unsupported = data_fixture.create_summary_widget(dashboard=dashboard)
    assert (
        DashboardDispatchContext(HttpRequest(), dashboard=dashboard)[
            f"widget_data.{unsupported.id}"
        ]
        is None
    )
    for widget_id in [foreign.id, 999999]:
        with pytest.raises(InvalidFormulaContext):
            context[f"widget_data.{widget_id}"]
    TrashHandler.trash(None, dashboard.workspace, dashboard, widget)
    with pytest.raises(InvalidFormulaContext):
        DashboardDispatchContext(HttpRequest(), dashboard=dashboard)[
            f"widget_data.{widget.id}"
        ]
    for path in [[], ["abc"], [str(widget.id), "extra"]]:
        with pytest.raises(BaserowFormulaSyntaxError):
            WidgetDataProviderType().is_valid(path)


@pytest.mark.django_db
@pytest.mark.parametrize("operator", ["AND", "OR"])
def test_clearing_preserves_selected_view_filtering(
    data_fixture, filter_dashboard, operator
):
    _, _, dashboard, source, widget, _ = filter_dashboard
    service = source.service.specific
    view = data_fixture.create_grid_view(table=service.table)
    data_fixture.create_view_filter(
        view=view, field=service.field, type="higher_than", value="10"
    )
    service.view = view
    service.filter_type = operator
    service.save()
    context = DashboardDispatchContext(
        HttpRequest(), dashboard=dashboard, data={"widget_data": {str(widget.id): ""}}
    )
    assert DashboardDataSourceHandler().dispatch_data_source(source, context) == {
        "result": "60",
        "_is_filtered": True,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "behavior,expected",
    [("apply_nothing", "70"), ("apply_alternative", "20")],
)
def test_empty_policy_and_constant_dependencies(filter_dashboard, behavior, expected):
    _, _, dashboard, source, widget, condition = filter_dashboard
    link = widget.target_filters[0]
    link["empty_behavior"] = behavior
    link["group"]["filters"][0]["value"] = BaserowFormulaObject.create(
        "Alpha", mode="raw"
    )
    link["alternative_group"] = {
        "filter_type": "OR",
        "filter_groups": [],
        "filters": [
            {**condition, "value": BaserowFormulaObject.create("Beta", mode="raw")}
        ],
    }
    widget.save()
    assert DashboardDataSourceHandler().dispatch_data_source(
        source,
        DashboardDispatchContext(
            HttpRequest(),
            dashboard=dashboard,
            data={"widget_data": {str(widget.id): ""}},
        ),
    ) == {
        "result": expected,
        **({"_is_filtered": True} if behavior == "apply_alternative" else {}),
    }
    link["group"]["filters"][0]["value"] = BaserowFormulaObject.create(
        "Alpha", mode="raw"
    )
    widget.save()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "expression, expected",
    [
        ("{day}", "2028-02-29"),
        ("concat({day}, '/', day({day}))", "2028-02-29/29"),
        ("{day} = '2028-02-29'", True),
        ("{day} > '2028-02-28'", True),
    ],
)
def test_date_filter_default_in_runtime_formulas(data_fixture, expression, expected):
    dashboard = data_fixture.create_dashboard_application()
    widget = DateFilterWidget.objects.create(
        dashboard=dashboard, title="Day", default_value="2028-02-29"
    )
    selected = f"get('widget_data.{widget.id}')"
    formula = BaserowFormulaObject.create(
        expression.format(day=selected), mode="advanced"
    )
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)

    result = resolve_formula(formula, formula_runtime_function_registry, context)
    assert result == expected


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_switch_date_filter_modes_and_undo(api_client, data_fixture, filter_dashboard):
    from baserow.contrib.dashboard.widgets.actions import UpdateWidgetActionType
    from baserow.core.action.handler import ActionHandler
    from baserow.core.action.scopes import ApplicationActionScopeType
    from baserow.test_utils.helpers import assert_undo_redo_actions_are_valid

    user, token, dashboard, source, text_filter, _ = filter_dashboard
    widget = DateFilterWidget.objects.create(
        dashboard=dashboard, title="Order dates", default_value="2028-02-29"
    )
    day_field = data_fixture.create_date_field(table=source.service.specific.table)
    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    headers = {
        "HTTP_AUTHORIZATION": f"JWT {token}",
        "HTTP_CLIENTSESSIONID": "range-default",
    }

    def update(**values):
        response = api_client.patch(url, values, format="json", **headers)
        assert response.status_code == 200, response.json()
        result = response.json()
        return result["mode"], result["default_value"], result["default_end_date"]

    assert update(mode="range") == ("range", "2028-02-29", "2028-02-29")
    assert update(mode="date") == ("date", "2028-02-29", None)
    assert update(mode="range") == ("range", "2028-02-29", "2028-02-29")
    assert update(default_end_date="2028-03-10") == (
        "range",
        "2028-02-29",
        "2028-03-10",
    )
    update(
        target_filters=[
            {
                "target_widget_id": text_filter.target_filters[0]["target_widget_id"],
                "group": {
                    "filter_type": "AND",
                    "filters": [
                        {
                            "field": day_field.id,
                            "type": "date_is_on_or_before",
                            "value": BaserowFormulaObject.create(
                                f"get('widget_data.{widget.id}.end')"
                            ),
                        }
                    ],
                },
            }
        ]
    )

    def read_settings():
        response = api_client.get(
            reverse(
                "api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id}
            ),
            **headers,
        )
        assert response.status_code == 200, response.json()
        result = next(item for item in response.json() if item["id"] == widget.id)
        return {
            key: result[key]
            for key in ["mode", "default_value", "default_end_date", "target_filters"]
        }

    saved = read_settings()
    assert update(mode="date") == ("date", None, None)
    cleared = read_settings()
    assert cleared["target_filters"][0]["group"]["filters"] == [
        {
            "field": day_field.id,
            "type": "date_is_on_or_before",
            "value": BaserowFormulaObject.create(),
        }
    ]
    scopes = [ApplicationActionScopeType.value(application_id=dashboard.id)]
    undone = ActionHandler.undo(user, scopes, "range-default")
    assert_undo_redo_actions_are_valid(undone, [UpdateWidgetActionType])
    assert read_settings() == saved
    redone = ActionHandler.redo(user, scopes, "range-default")
    assert_undo_redo_actions_are_valid(redone, [UpdateWidgetActionType])
    assert read_settings() == cleared


@pytest.mark.parametrize(
    "mode, formula, clear",
    [
        # The picker's references to the other mode's value are cleared,
        # however they are spelled.
        ("date", "get('widget_data.2.start')", True),
        ("date", ' ( GET("widget_data.2.end") ) ', True),
        ("range", "get('widget_data.2')", True),
        # References that still fit the new mode are kept.
        ("date", "get('widget_data.2')", False),
        ("range", "get('widget_data.2.start')", False),
        # Other widgets, literals and unfinished formulas are kept.
        ("date", "get('widget_data.20.start')", False),
        ("date", "'widget_data.2.end'", False),
        ("range", "get('widget_data.2'", False),
        # Formulas written by hand are kept, even when they don't fit the mode.
        ("date", "concat(get('widget_data.2.end'), '')", False),
        (
            "range",
            "if(is_empty(get('widget_data.2')), '', get('widget_data.2'))",
            False,
        ),
    ],
)
def test_switch_date_filter_mode_clears_other_mode_references(mode, formula, clear):
    from baserow.contrib.dashboard.widgets.widget_types import DateFilterWidgetType

    widget = DateFilterWidget(id=2, mode="date" if mode == "range" else "range")
    value = BaserowFormulaObject.create(formula, mode="advanced")
    literal = BaserowFormulaObject.create("2026-12-01", mode="raw")
    widget.target_filters = [
        {
            "target_widget_id": 3,
            "group": {"filters": [{"value": literal}]},
            "alternative_group": {"filters": [{"value": value}]},
        }
    ]

    edited = DateFilterWidgetType().prepare_edited_values({"mode": mode}, widget)
    assert ("target_filters" in edited) == clear
    link = edited.get("target_filters", widget.target_filters)[0]
    assert link["group"]["filters"][0]["value"] == literal
    assert link["alternative_group"]["filters"][0][
        "value"
    ] == BaserowFormulaObject.create("" if clear else formula, mode="advanced")


@pytest.mark.django_db
def test_range_filter_value_in_formulas_and_import(data_fixture):
    from baserow.contrib.dashboard.formula_importer import import_formula

    dashboard = data_fixture.create_dashboard_application()
    widget = DateFilterWidget.objects.create(
        dashboard=dashboard, title="Order dates", mode="range"
    )
    value = {"start": "2028-02-29", "end": "2028-03-01"}
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={"widget_data": {str(widget.id): value}},
    )
    assert context[f"widget_data.{widget.id}"] == value
    for endpoint, expected in value.items():
        formula = BaserowFormulaObject.create(
            f"get('widget_data.{widget.id}.{endpoint}')"
        )
        assert (
            resolve_formula(formula, formula_runtime_function_registry, context)
            == expected
        )
        copied = import_formula(formula, {"dashboard_widgets": {widget.id: 123}})
        assert copied["formula"] == f"get('widget_data.123.{endpoint}')"


@pytest.mark.django_db
@pytest.mark.parametrize("public", [True, False])
def test_dispatch_inclusive_date_range(
    api_client, data_fixture, filter_dashboard, public
):
    user, token, dashboard, source, text_filter, _ = filter_dashboard
    service = source.service.specific
    field = data_fixture.create_date_field(table=service.table, date_include_time=True)
    # The first and last minutes fall on the selected days in New York. The
    # range includes the change from daylight saving time to standard time.
    RowHandler().create_rows(
        user,
        service.table,
        [
            {field.db_column: when, service.field.db_column: price}
            for when, price in [
                ("2026-10-31T03:59:59Z", 1),
                ("2026-10-31T04:00:00Z", 2),
                ("2026-11-01T04:00:00Z", 4),
                ("2026-11-02T04:59:59Z", 8),
                ("2026-11-02T05:00:00Z", 16),
            ]
        ],
    )
    widget = DateFilterWidget.objects.create(
        dashboard=dashboard,
        title="Order dates",
        mode="range",
        default_value="2026-10-31",
        default_end_date="2026-11-01",
    )
    widget_url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    response = api_client.patch(
        widget_url,
        {
            "target_filters": [
                {
                    "target_widget_id": text_filter.target_filters[0][
                        "target_widget_id"
                    ],
                    "group": {
                        "filter_type": "AND",
                        "filters": [
                            {
                                "field": field.id,
                                "type": operator,
                                "value": BaserowFormulaObject.create(
                                    f"get('widget_data.{widget.id}.{endpoint}')"
                                ),
                            }
                            for operator, endpoint in [
                                ("date_is_on_or_after", "start"),
                                ("date_is_on_or_before", "end"),
                            ]
                        ],
                    },
                    "empty_behavior": "apply_nothing",
                }
            ]
        },
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    url = reverse(
        "api:dashboard:public:data_source_dispatch"
        if public
        else "api:dashboard:data_sources:dispatch",
        kwargs={"slug": dashboard.slug, "data_source_id": source.id}
        if public
        else {"data_source_id": source.id},
    )

    def dispatch(widget_data):
        return api_client.post(
            url,
            {
                "widget_data": {str(text_filter.id): "", **widget_data},
                "timezone": "America/New_York",
            },
            format="json",
            **({} if public else headers),
        )

    for selection, expected in [
        ({}, "14"),
        ({str(widget.id): {"start": "2026-11-01", "end": "2026-11-01"}}, "12"),
        ({str(widget.id): ""}, "101"),
    ]:
        response = dispatch(selection)
        assert response.status_code == 200, response.json()
        assert response.json()["result"] == expected
    for invalid in [
        "2026-11-01",
        {},
        {"start": "2026-11-01"},
        {"start": "2026-11-02", "end": "2026-11-01"},
        {"start": "2026-02-29", "end": "2026-11-01"},
        {"start": "2026-11-01", "end": "2026-11-01", "extra": 1},
    ]:
        assert dispatch({str(widget.id): invalid}).status_code == 400

    # Existing conditions stay editable when their widget switches mode.
    response = api_client.patch(widget_url, {"mode": "date"}, format="json", **headers)
    assert response.status_code == 200, response.json()
    links = response.json()["target_filters"]
    assert [item["value"] for item in links[0]["group"]["filters"]] == [
        BaserowFormulaObject.create(),
        BaserowFormulaObject.create(),
    ]
    response = dispatch({str(widget.id): "2026-11-01"})
    assert response.status_code == 200, response.json()
    assert response.json() == {"result": "101"}

    # Refill only the lower bound. The empty upper bound must not exclude rows.
    links[0]["group"]["filters"][0]["value"] = BaserowFormulaObject.create(
        f"get('widget_data.{widget.id}')"
    )
    response = api_client.patch(
        widget_url, {"target_filters": links}, format="json", **headers
    )
    assert response.status_code == 200, response.json()
    response = dispatch({str(widget.id): "2026-11-01"})
    assert response.status_code == 200, response.json()
    assert response.json() == {"result": "28", "_is_filtered": True}

    links[0]["group"]["filters"] = [
        {
            "field": field.id,
            "type": "date_is",
            "value": BaserowFormulaObject.create(f"get('widget_data.{widget.id}')"),
        }
    ]
    response = api_client.patch(
        widget_url, {"target_filters": links}, format="json", **headers
    )
    assert response.status_code == 200, response.json()
    response = api_client.patch(widget_url, {"mode": "range"}, format="json", **headers)
    assert response.status_code == 200, response.json()
    assert (
        response.json()["target_filters"][0]["group"]["filters"][0]["value"]
        == BaserowFormulaObject.create()
    )
    response = dispatch({str(widget.id): {"start": "2026-10-31", "end": "2026-11-01"}})
    assert response.status_code == 200, response.json()
    assert response.json() == {"result": "101"}

    # Formulas written by hand are kept on a switch. One that resolves to no date
    # in the current mode is left out instead of matching no rows.
    response = api_client.patch(widget_url, {"mode": "date"}, format="json", **headers)
    assert response.status_code == 200, response.json()
    for formula, expected in [
        (f"concat(get('widget_data.{widget.id}.start'), '')", {"result": "101"}),
        (
            f"if(is_empty(get('widget_data.{widget.id}')), '2026-10-31', "
            f"get('widget_data.{widget.id}'))",
            {"result": "12", "_is_filtered": True},
        ),
    ]:
        links[0]["group"]["filters"][0]["value"] = BaserowFormulaObject.create(
            formula, mode="advanced"
        )
        response = api_client.patch(
            widget_url, {"target_filters": links}, format="json", **headers
        )
        assert response.status_code == 200, response.json()
        response = dispatch({str(widget.id): "2026-11-01"})
        assert response.status_code == 200, response.json()
        assert response.json() == expected

    # Back in range mode, the last formula keeps reading the whole value. That is
    # a range, not one date, so it's left out too.
    response = api_client.patch(widget_url, {"mode": "range"}, format="json", **headers)
    assert response.status_code == 200, response.json()
    assert response.json()["target_filters"] == links
    response = dispatch({str(widget.id): {"start": "2026-11-01", "end": "2026-11-01"}})
    assert response.status_code == 200, response.json()
    assert response.json() == {"result": "101"}


@pytest.mark.django_db
@pytest.mark.parametrize("selection", [["2026-11-02"], []])
def test_date_filter_conditions_without_a_date_are_left_out(
    filter_dashboard, selection
):
    """
    A date condition is applied once per date of a list, like the dates selected in
    a multiple dropdown. A whole range or an empty list has no date to compare to.
    """

    from baserow.contrib.dashboard.widgets.widget_types import DateFilterWidgetType

    _, _, dashboard, source, _, _ = filter_dashboard
    target = SummaryWidget.objects.get(data_source=source)
    days = TextFilterWidget.objects.create(
        dashboard=dashboard, title="Days", mode="dropdown", multiple=True
    )
    widget = DateFilterWidget.objects.create(
        dashboard=dashboard, title="When", mode="range"
    )
    conditions = [
        {
            "field": 1,
            "type": "date_is",
            "value": BaserowFormulaObject.create(
                f"get('widget_data.{source.id}')", mode="advanced"
            ),
        }
        for source in (days, widget)
    ]
    widget.target_filters = [
        {
            "target_widget_id": target.id,
            "group": {"filter_type": "OR", "filters": conditions},
        }
    ]
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={
            "widget_data": {
                str(days.id): selection,
                str(widget.id): {"start": "2026-11-01", "end": "2026-11-02"},
            }
        },
    )

    group = DateFilterWidgetType().get_runtime_filter(widget, target, context)
    if selection:
        assert group["filters"] == conditions[:1]
    else:
        assert group is None


@pytest.mark.django_db
def test_service_filter_accepts_iso_day_from_formula(data_fixture, filter_dashboard):
    user, _, dashboard, source, text_widget, _ = filter_dashboard
    service = source.service.specific
    field = data_fixture.create_date_field(table=service.table, date_include_time=True)
    RowHandler().create_rows(
        user,
        service.table,
        [
            {field.db_column: "2026-12-01T04:59:59Z", service.field.db_column: 3},
            {field.db_column: "2026-12-01T05:00:00Z", service.field.db_column: 7},
        ],
    )
    date_widget = DateFilterWidget.objects.create(dashboard=dashboard, title="Day")
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=field,
        type="date_is",
        value=BaserowFormulaObject.create(
            f"concat(get('widget_data.{date_widget.id}'), '')", mode="advanced"
        ),
    )
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={
            "timezone": "America/New_York",
            "widget_data": {str(text_widget.id): "", str(date_widget.id): "2026-11-30"},
        },
    )
    result = DashboardDataSourceHandler().dispatch_data_source(source, context)
    assert result["result"] == "3"


@pytest.mark.django_db
@pytest.mark.parametrize("formula", ["now()", "today()"])
def test_public_empty_filter_with_date_formula_on_date_lookup(
    api_client, data_fixture, filter_dashboard, formula
):
    user, _, dashboard, source, widget, _ = filter_dashboard
    service = source.service.specific
    table = service.table
    calendar = data_fixture.create_database_table(database=table.database)
    day = data_fixture.create_date_field(table=calendar, primary=True)
    dates = data_fixture.create_link_row_field(table=table, link_row_table=calendar)
    lookup = data_fixture.create_lookup_field(
        table=table,
        through_field=dates,
        target_field=day,
        through_field_name=dates.name,
        target_field_name=day.name,
    )
    event = RowHandler().create_row(
        user, calendar, {day.db_column: timezone.localdate()}
    )
    RowHandler().create_row(
        user, table, {dates.db_column: [event.id], service.field.db_column: 5}
    )
    link = widget.target_filters[0]
    link["empty_behavior"] = "apply_alternative"
    link["alternative_group"] = {
        "filter_type": "AND",
        "filters": [
            {
                "field": lookup.id,
                "type": "has_date_within",
                "value": BaserowFormulaObject.create(formula, mode="advanced"),
            }
        ],
    }
    widget.save()

    response = api_client.post(
        reverse(
            "api:dashboard:public:data_source_dispatch",
            kwargs={"slug": dashboard.slug, "data_source_id": source.id},
        ),
        {"widget_data": {str(widget.id): ""}},
        format="json",
    )

    assert response.status_code == 200, response.json()
    # An ordinary formula must provide its own multi-step date operator.
    assert response.json() == {"result": None, "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize("operator", ["AND", "OR"])
def test_permanent_and_contributed_groups(data_fixture, filter_dashboard, operator):
    """Contributed groups always narrow permanent filters, including OR sources."""

    _, _, dashboard, source, widget, condition = filter_dashboard
    service = source.service.specific
    service.filter_type = operator
    service.save()

    data_fixture.create_local_baserow_table_service_filter(
        service=source.service.specific,
        field_id=condition["field"],
        type="equal",
        value=BaserowFormulaObject.create("Beta", mode="raw"),
    )
    assert DashboardDataSourceHandler().dispatch_data_source(
        source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    ) == {"result": None, "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "invalid",
    ["foreign", "duplicate", "field", "cycle", "empty_behavior", "enabled"],
)
def test_invalid_target_configuration(data_fixture, filter_dashboard, invalid):
    from rest_framework.exceptions import ValidationError

    _, _, dashboard, source, widget, condition = filter_dashboard
    link = widget.target_filters[0]
    if invalid == "enabled":
        link["enabled"] = "false"
    elif invalid == "empty_behavior":
        link["empty_behavior"] = "apply_group"
    elif invalid == "foreign":
        link["target_widget_id"] = data_fixture.create_summary_widget().id
    elif invalid == "duplicate":
        widget.target_filters.append(link)
    elif invalid == "field":
        condition["field"] = data_fixture.create_text_field().id
    else:
        link["group"]["filter_groups"] = [
            {"id": "a", "parent_group": "a", "filter_type": "AND"}
        ]
    with pytest.raises(ValidationError):
        widget.get_type().prepare_value_for_db(
            {"target_filters": widget.target_filters}, instance=widget
        )


@pytest.mark.django_db
@pytest.mark.parametrize("deferred", [False, True])
@pytest.mark.parametrize("enabled", [True, False])
def test_target_import(filter_dashboard, deferred, enabled, monkeypatch):
    _, _, dashboard, source, widget, _ = filter_dashboard
    widget.target_filters[0]["enabled"] = enabled
    widget.save()
    app_type = DashboardApplicationType()
    config = ImportExportConfig(include_permission_data=True)
    mapping = {}
    from baserow.contrib.dashboard.widgets.registries import widget_type_registry

    finalized = []
    target = SummaryWidget.objects.get(data_source=source)

    summary_type = widget_type_registry.get("summary")
    original_widget_after_import = summary_type.after_import

    def finalize_summary(instance, id_mapping, **kwargs):
        assert kwargs["import_export_config"] is config
        assert widget.id in id_mapping["dashboard_widgets"]
        assert target.id in id_mapping["dashboard_widgets"]
        assert TextFilterWidget.objects.filter(dashboard=instance.dashboard).exists()
        finalized.append(instance.id)
        return original_widget_after_import(instance, id_mapping, **kwargs)

    monkeypatch.setattr(summary_type, "after_import", finalize_summary)

    source_type = source.service.specific.get_type()
    original_after_import = source_type.after_import
    finalized_sources = []

    def finalize_source(instance, id_mapping, **kwargs):
        assert widget.id in id_mapping["dashboard_widgets"]
        assert target.id in id_mapping["dashboard_widgets"]
        assert kwargs["import_export_config"] is config
        finalized_sources.append(instance.id)
        updated_models = original_after_import(instance, id_mapping, **kwargs)
        instance.sample_data = {"finalized": True}
        updated_models.add(instance)
        return updated_models

    monkeypatch.setattr(source_type, "after_import", finalize_source)
    with deferred_callback_context() if deferred else nullcontext():
        copied = app_type.import_serialized(
            dashboard.workspace,
            app_type.export_serialized(dashboard, config),
            config,
            mapping,
        )
        if deferred:
            assert finalized == []
            assert finalized_sources == []
            # Relational links are written after all target IDs are remapped.
            assert TextFilterWidget.objects.get(dashboard=copied).target_filters == []
    copied_widget = TextFilterWidget.objects.get(dashboard=copied)
    copied_target = SummaryWidget.objects.get(dashboard=copied)
    assert finalized == [copied_target.id]
    assert finalized_sources == [copied_target.data_source.service_id]
    assert copied_target.data_source.service.sample_data == {"finalized": True}
    assert copied_widget.target_filters[0]["target_widget_id"] == copied_target.id
    assert copied_widget.target_filters[0]["enabled"] is enabled
    assert (
        str(copied_widget.id)
        in copied_widget.target_filters[0]["group"]["filters"][0]["value"]["formula"]
    )


@pytest.mark.django_db
@pytest.mark.parametrize("enabled", [True, False])
def test_public_configuration_privacy(api_client, filter_dashboard, enabled):
    _, _, dashboard, source, widget, _ = filter_dashboard
    widget.target_filters[0]["enabled"] = enabled
    widget.save()
    response = api_client.get(
        reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    )
    assert response.status_code == 200
    assert "widget_dependencies" not in response.json()["data_sources"][0]
    public_input = next(
        item for item in response.json()["widgets"] if item["id"] == widget.id
    )
    assert public_input["target_widget_ids"] == (
        [widget.target_filters[0]["target_widget_id"]] if enabled else []
    )
    assert "filters" not in response.json()["data_sources"][0]
    for item in response.json()["widgets"]:
        assert "target_filters" not in item


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_target_delete_undo_redo(filter_dashboard):
    from baserow.contrib.dashboard.widgets.actions import DeleteWidgetActionType
    from baserow.core.action.handler import ActionHandler
    from baserow.core.action.scopes import ApplicationActionScopeType

    user, _, dashboard, source, widget, _ = filter_dashboard
    user.web_socket_id = "test"
    from baserow.api.sessions import set_untrusted_client_session_id

    set_untrusted_client_session_id(user, "target-links")
    target = SummaryWidget.objects.get(data_source=source)
    original = widget.target_filters
    DeleteWidgetActionType.do(user, target.id)
    widget.refresh_from_db()
    assert widget.target_filters == []
    scopes = [ApplicationActionScopeType.value(application_id=dashboard.id)]
    actions = ActionHandler.undo(user, scopes, "target-links")
    assert actions and not actions[0].error
    widget.refresh_from_db()
    assert widget.target_filters == original
    actions = ActionHandler.redo(user, scopes, "target-links")
    assert actions and not actions[0].error
    widget.refresh_from_db()
    assert widget.target_filters == []


@pytest.mark.django_db
def test_nested_contribution_and_source_change(data_fixture, filter_dashboard):

    _, _, dashboard, source, widget, condition = filter_dashboard
    group = widget.target_filters[0]["group"]
    group["filter_groups"] = [
        {"id": "parent", "parent_group": None, "filter_type": "OR"},
        {"id": "child", "parent_group": "parent", "filter_type": "AND"},
    ]
    condition["group"] = "child"
    group["filters"].append(
        {
            **condition,
            "group": "parent",
            "value": BaserowFormulaObject.create("Beta", mode="raw"),
        }
    )
    widget.save()
    assert DashboardDataSourceHandler().dispatch_data_source(
        source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    ) == {"result": "30", "_is_filtered": True}
    service = source.service.specific
    service.table = data_fixture.create_database_table(database=service.table.database)
    service.field = data_fixture.create_number_field(table=service.table)
    service.save()
    with pytest.raises(ServiceImproperlyConfiguredDispatchException):
        DashboardDataSourceHandler().dispatch_data_source(
            source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
        )
    widget.refresh_from_db()
    assert widget.target_filters[0]["group"]["filters"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,status",
    [
        ("get('widget_data.999')", 200),
        ("concat(get('widget_data.999'), get('widget_data.123'))", 200),
        ("concat(", 400),
    ],
)
def test_filter_formula_validation_is_not_restricted_to_owner(
    api_client, filter_dashboard, formula, status
):
    """Accept cross-widget references while retaining normal formula validation."""
    _, token, _, _, widget, condition = filter_dashboard
    original = condition["value"]["formula"]
    condition["value"] = BaserowFormulaObject.create(formula)
    response = api_client.patch(
        reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id}),
        {"target_filters": widget.target_filters},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == status, response.json()
    widget.refresh_from_db()
    assert widget.target_filters[0]["group"]["filters"][0]["value"]["formula"] == (
        formula if status == 200 else original
    )


@pytest.mark.django_db
def test_whitespace_activates_constant_only_group(filter_dashboard):
    _, _, dashboard, source, widget, condition = filter_dashboard
    condition["value"] = BaserowFormulaObject.create("Beta", mode="raw")
    widget.save()
    for value, expected in [("", "70"), (" ", "20")]:
        with local_cache.context():
            assert DashboardDataSourceHandler().dispatch_data_source(
                source,
                DashboardDispatchContext(
                    HttpRequest(),
                    dashboard=dashboard,
                    data={"widget_data": {str(widget.id): value}},
                ),
            ) == {"result": expected, **({"_is_filtered": True} if value != "" else {})}


@pytest.mark.django_db
def test_import_remaps_contributed_fields_and_results(data_fixture, filter_dashboard):
    from copy import deepcopy

    user, _, dashboard, source, widget, condition = filter_dashboard
    original = source.service.specific
    table = data_fixture.create_database_table(database=original.table.database)
    name = data_fixture.create_text_field(table=table)
    amount = data_fixture.create_number_field(table=table)
    RowHandler().create_rows(
        user,
        table,
        [
            {name.db_column: "Alpha", amount.db_column: 100},
            {name.db_column: "Beta", amount.db_column: 200},
        ],
    )
    widget.target_filters[0]["empty_behavior"] = "apply_alternative"
    widget.target_filters[0]["alternative_group"] = deepcopy(
        widget.target_filters[0]["group"]
    )
    widget.target_filters[0]["alternative_group"]["filters"][0]["value"] = (
        BaserowFormulaObject.create("Beta", mode="raw")
    )
    widget.save()
    mapping = {
        "database_tables": {original.table_id: table.id},
        "database_fields": {condition["field"]: name.id, original.field_id: amount.id},
    }
    app_type = DashboardApplicationType()
    config = ImportExportConfig(include_permission_data=True)
    copied = app_type.import_serialized(
        dashboard.workspace,
        app_type.export_serialized(dashboard, config),
        config,
        mapping,
    )
    copied_widget = TextFilterWidget.objects.get(dashboard=copied)
    target = SummaryWidget.objects.get(dashboard=copied)
    integration = target.data_source.service.integration.specific
    integration.authorized_subject_type = "auth.User"
    integration.authorized_subject_id = user.id
    integration.save()
    for key in ("group", "alternative_group"):
        assert copied_widget.target_filters[0][key]["filters"][0]["field"] == name.id
    for value, expected in [("Alpha", "100"), ("", "200")]:
        with local_cache.context():
            assert DashboardDataSourceHandler().dispatch_data_source(
                target.data_source,
                DashboardDispatchContext(
                    HttpRequest(),
                    dashboard=copied,
                    data={"widget_data": {str(copied_widget.id): value}},
                ),
            ) == {"result": expected, "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize("exclude_sensitive_data", [True, False])
def test_target_export_empties_member_conditions(
    filter_dashboard, exclude_sensitive_data
):
    user, _, dashboard, _, widget, condition = filter_dashboard
    member = BaserowFormulaObject.create(str(user.id), mode="raw")
    condition.update(type="user_is", value=member)
    widget.save()
    config = ImportExportConfig(
        include_permission_data=False, exclude_sensitive_data=exclude_sensitive_data
    )

    exported = DashboardApplicationType().export_serialized(dashboard, config)

    [link] = next(w for w in exported["widgets"] if w["type"] == "text_filter")[
        "target_filters"
    ]
    assert link["group"]["filters"][0]["value"] == (
        BaserowFormulaObject.create("", mode="raw")
        if exclude_sensitive_data
        else member
    )
    widget.refresh_from_db()
    assert widget.target_filters[0]["group"]["filters"][0]["value"] == member


@pytest.mark.django_db
@pytest.mark.undo_redo
@pytest.mark.parametrize("disable", [False, True])
def test_contribution_update_undo_redo(filter_dashboard, disable):
    from baserow.api.sessions import set_untrusted_client_session_id
    from baserow.contrib.dashboard.widgets.actions import UpdateWidgetActionType
    from baserow.core.action.handler import ActionHandler
    from baserow.core.action.scopes import ApplicationActionScopeType

    user, _, dashboard, source, widget, condition = filter_dashboard
    set_untrusted_client_session_id(user, "contribution-update")
    if disable:
        widget.target_filters[0]["enabled"] = False
    else:
        condition["value"] = BaserowFormulaObject.create("Beta", mode="raw")
    UpdateWidgetActionType.do(
        user, widget.id, "text_filter", {"target_filters": widget.target_filters}
    )
    scopes = [ApplicationActionScopeType.value(application_id=dashboard.id)]
    for operation, expected in [
        (None, "70" if disable else "20"),
        (ActionHandler.undo, "10"),
        (ActionHandler.redo, "70" if disable else "20"),
    ]:
        if operation:
            actions = operation(user, scopes, "contribution-update")
            assert actions and not actions[0].error
        with local_cache.context():
            assert DashboardDataSourceHandler().dispatch_data_source(
                source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
            ) == {
                "result": expected,
                **({"_is_filtered": True} if expected != "70" else {}),
            }


@pytest.mark.django_db
def test_widget_type_hooks_control_dispatch(filter_dashboard, monkeypatch):
    """Runtime behavior follows widget hooks regardless of display/filter flags."""
    from baserow.contrib.dashboard.api.data_sources.serializers import (
        DashboardDispatchSerializer,
    )
    from baserow.contrib.dashboard.widgets.mixins import FilterWidgetTypeMixin
    from baserow.contrib.dashboard.widgets.registries import (
        WidgetType,
        widget_type_registry,
    )

    _, _, dashboard, source, widget, condition = filter_dashboard
    original_lookup = widget_type_registry.get_by_model

    class FutureFilterWidgetType(FilterWidgetTypeMixin, WidgetType):
        type = "future_filter"
        model_class = TextFilterWidget

        def get_dispatch_data(self, instance, values):
            return values.get(str(instance.id), "Beta")

        def validate_dispatch_data(self, instance, value):
            return value

        def get_target_filters(self, instance):
            # Exercise the accessor instead of relying on the stored link list.
            return widget.target_filters

    future_type = FutureFilterWidgetType()
    monkeypatch.setattr(
        widget_type_registry,
        "get_by_model",
        lambda model: (
            future_type
            if model is TextFilterWidget or isinstance(model, TextFilterWidget)
            else original_lookup(model)
        ),
    )
    widget.target_filters[0]["group"]["filters"][0]["value"] = (
        BaserowFormulaObject.create(f"get('widget_data.{widget.id}')")
    )
    widget.filter_targets.all().delete()

    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    with local_cache.context():
        assert DashboardDataSourceHandler().dispatch_data_source(source, context) == {
            "result": "20",
            "_is_filtered": True,
        }
    serializer = DashboardDispatchSerializer(
        data={"widget_data": {str(widget.id): "Alpha"}},
        context={"dashboard": dashboard},
    )
    assert serializer.is_valid(), serializer.errors

    # Flags do not control whether runtime hooks are consulted.
    monkeypatch.setattr(future_type, "is_filter_widget", False)
    display_type = original_lookup(SummaryWidget)
    monkeypatch.setattr(display_type, "is_display_widget", False)
    with local_cache.context():
        assert DashboardDataSourceHandler().dispatch_data_source(
            source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
        ) == {"result": "20", "_is_filtered": True}

    # A type opts out by returning no contribution from its hook.
    monkeypatch.setattr(future_type, "get_runtime_filter", lambda *args: None)
    with local_cache.context():
        assert DashboardDataSourceHandler().dispatch_data_source(
            source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
        ) == {"result": "70"}

    monkeypatch.setattr(display_type, "get_data_source", lambda *args: None)
    with local_cache.context():
        assert (
            DashboardDispatchContext(
                HttpRequest(), dashboard=dashboard
            ).get_runtime_filters(source.service.specific)
            == []
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operator,second_value,expected",
    [("OR", "Beta", "20"), ("OR", "", "30"), ("AND", "Beta", None)],
)
def test_multiple_filters_own_independent_group_operators(
    filter_dashboard, data_fixture, operator, second_value, expected
):
    """Two inputs intersect their groups while preserving each group's operator."""
    _, _, dashboard, source, first, condition = filter_dashboard
    group = first.target_filters[0]["group"]
    group["filter_type"] = operator
    group["filters"] = [
        {**condition, "value": BaserowFormulaObject.create(value, mode="raw")}
        for value in ["Alpha", "Beta"]
    ]
    first.save()
    second = TextFilterWidget.objects.create(
        dashboard=dashboard, title="Second filter", grid_width=2, grid_height=4
    )
    second.target_filters = [
        {
            "target_widget_id": first.target_filters[0]["target_widget_id"],
            "group": {
                "filter_type": "AND",
                "filter_groups": [],
                "filters": [
                    {
                        **condition,
                        "value": BaserowFormulaObject.create(
                            f"get('widget_data.{second.id}')"
                        ),
                    }
                ],
            },
            "empty_behavior": "apply_nothing",
        }
    ]
    second.save()
    data_fixture.create_local_baserow_table_service_filter(
        service=source.service.specific,
        field_id=condition["field"],
        type="not_equal",
        value=BaserowFormulaObject.create(" ", mode="raw"),
    )
    assert DashboardDataSourceHandler().dispatch_data_source(
        source,
        DashboardDispatchContext(
            HttpRequest(),
            dashboard=dashboard,
            data={
                "widget_data": {str(first.id): "active", str(second.id): second_value}
            },
        ),
    ) == {"result": expected, "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize("operator", ["AND", "OR"])
def test_widget_inputs_are_combined_with_and(filter_dashboard, operator):
    """Each active widget narrows results regardless of the stored source operator."""
    _, _, dashboard, source, first, condition = filter_dashboard
    service = source.service.specific
    service.filter_type = operator
    service.save()
    second = TextFilterWidget.objects.create(
        dashboard=dashboard, title="Second", grid_width=2, grid_height=4
    )
    second.target_filters = [
        {
            "target_widget_id": first.target_filters[0]["target_widget_id"],
            "empty_behavior": "apply_nothing",
            "group": {
                "filter_type": "AND",
                "filter_groups": [],
                "filters": [
                    {
                        **condition,
                        "value": BaserowFormulaObject.create(
                            f"get('widget_data.{second.id}')"
                        ),
                    }
                ],
            },
        }
    ]
    second.save()
    for a, b, expected in [
        ("Alpha", "Beta", None),
        ("Alpha", "", "10"),
        ("", "Beta", "20"),
        ("", "", "70"),
    ]:
        with local_cache.context():
            assert DashboardDataSourceHandler().dispatch_data_source(
                source,
                DashboardDispatchContext(
                    HttpRequest(),
                    dashboard=dashboard,
                    data={"widget_data": {str(first.id): a, str(second.id): b}},
                ),
            ) == {
                "result": expected,
                **({"_is_filtered": True} if bool(a or b) else {}),
            }


@pytest.mark.django_db
def test_import_finalizes_shared_widget_source_once(filter_dashboard, monkeypatch):
    """Two display widgets sharing a source must not remap its formulas twice."""
    _, _, dashboard, source, owner, _ = filter_dashboard
    shared = SummaryWidget.objects.create(
        dashboard=dashboard,
        data_source=source,
        title="Shared source",
        grid_width=2,
        grid_height=4,
    )
    source_type = source.service.specific.get_type()
    original_after_import = source_type.after_import
    finalized = []

    def finalize_source(instance, id_mapping, **kwargs):
        assert owner.id in id_mapping["dashboard_widgets"]
        assert shared.id in id_mapping["dashboard_widgets"]
        finalized.append(instance.id)
        return original_after_import(instance, id_mapping, **kwargs)

    monkeypatch.setattr(source_type, "after_import", finalize_source)
    app_type = DashboardApplicationType()
    config = ImportExportConfig(include_permission_data=True)
    mapping = {}
    copied = app_type.import_serialized(
        dashboard.workspace,
        app_type.export_serialized(dashboard, config),
        config,
        mapping,
    )
    copied_sources = {
        widget.data_source_id
        for widget in SummaryWidget.objects.filter(dashboard=copied)
    }
    assert len(copied_sources) == 1
    assert finalized == [
        SummaryWidget.objects.filter(dashboard=copied).first().data_source.service_id
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("operator", ["AND", "OR"])
def test_runtime_filters_preserve_independent_nested_groups(
    data_fixture, filter_dashboard, operator
):
    """Independent permanent and runtime groups may reuse IDs without renaming."""
    _, _, dashboard, source, owner, condition = filter_dashboard
    service = source.service.specific
    service.filter_type = operator
    service.save()
    permanent = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="AND"
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        group=permanent,
        field_id=condition["field"],
        type="equal",
        value=BaserowFormulaObject.create("Beta", mode="raw"),
    )
    group = owner.target_filters[0]["group"]
    group["filter_groups"] = [
        {"id": str(permanent.id), "parent_group": None, "filter_type": "OR"},
        {"id": "child", "parent_group": str(permanent.id), "filter_type": "AND"},
    ]
    condition["group"] = "child"
    owner.save()
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    runtime_groups = context.get_runtime_filters(service)
    assert runtime_groups == [group]
    assert runtime_groups[0]["filter_groups"][0]["id"] == str(permanent.id)
    assert DashboardDataSourceHandler().dispatch_data_source(source, context) == {
        "result": None,
        "_is_filtered": True,
    }


@pytest.fixture
def context_options(data_fixture, filter_dashboard):
    """Configured options exist without any row using them."""
    _, _, _, source, widget, _ = filter_dashboard
    field = data_fixture.create_single_select_field(table=source.service.specific.table)
    data_fixture.create_select_option(field=field, value="Europe", color="blue")
    data_fixture.create_select_option(field=field, value="Americas", color="red")
    source.service = data_fixture.create_local_baserow_list_rows_service(
        table=source.service.specific.table,
        integration=source.service.specific.integration,
    )
    source.save()
    widget.mode = "dropdown"
    widget.options = BaserowFormulaObject.create(
        f"get('table_context.{source.service.specific.table_id}.field_{field.id}.*.value')"
    )
    widget.save()
    return field


@pytest.mark.django_db
@pytest.mark.parametrize("raw", [False, True])
def test_public_options_formula_and_referenced_context(
    api_client, filter_dashboard, context_options, data_fixture, raw
):
    """Public dropdowns receive their saved formula and the permitted option context."""
    _, _, dashboard, source, widget, _ = filter_dashboard
    if raw:
        widget.options = BaserowFormulaObject.create(
            f"table_context.{source.service.specific.table_id}.field_{context_options.id}",
            mode="raw",
        )
        widget.save()
    extra = data_fixture.create_single_select_field(table=source.service.specific.table)
    data_fixture.create_select_option(field=extra, value="Not referenced", color="blue")
    response = api_client.get(
        reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    )
    assert response.status_code == 200
    payload = response.json()
    public_widget = next(w for w in payload["widgets"] if w["id"] == widget.id)
    assert public_widget["options"] == widget.options
    context = next(s for s in payload["data_sources"] if s["id"] == source.id)[
        "context_data"
    ]
    assert [option["value"] for option in context[f"field_{context_options.id}"]] == [
        "Europe",
        "Americas",
    ]
    assert f"field_{extra.id}" not in context


@pytest.mark.django_db
def test_option_context_formula_scope_and_import(
    api_client, filter_dashboard, context_options
):
    from baserow.contrib.dashboard.data_providers import (
        dashboard_options_data_provider_registry,
    )
    from baserow.contrib.dashboard.formula_importer import import_formula

    _, token, _, source, widget, _ = filter_dashboard
    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    assert (
        api_client.patch(
            url, {"options": widget.options}, format="json", **headers
        ).status_code
        == 200
    )
    for path in [
        "table.1.*.field_1",
        "widget_data.1",
        "table_context.invalid.field_1",
    ]:
        assert (
            api_client.patch(
                url,
                {"options": BaserowFormulaObject.create(f"get('{path}')")},
                format="json",
                **headers,
            ).status_code
            == 400
        )
    result = import_formula(
        widget.options,
        {
            "database_tables": {
                source.service.specific.table_id: source.service.specific.table_id
            },
            "database_fields": {context_options.id: 5678},
        },
        data_provider_type_registry=dashboard_options_data_provider_registry,
    )
    assert (
        result["formula"]
        == f"get('table_context.{source.service.specific.table_id}.field_5678.*.value')"
    )


@pytest.mark.django_db
def test_filter_status_tracks_source_conditions_and_empty_groups(
    data_fixture, filter_dashboard
):
    _, _, dashboard, source, widget, condition = filter_dashboard
    widget.target_filters[0]["group"]["filters"] = []
    widget.save()
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    handler = DashboardDataSourceHandler()
    with local_cache.context():
        assert handler.dispatch_data_source(source, context) == {"result": "70"}
    stored_filter = data_fixture.create_local_baserow_table_service_filter(
        service=source.service.specific,
        field_id=condition["field"],
        type="equal",
        value=BaserowFormulaObject.create("Beta", mode="raw"),
    )
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    with local_cache.context():
        assert handler.dispatch_data_source(source, context) == {
            "result": "20",
            "_is_filtered": True,
        }
    stored_filter.delete()
    context = DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    with local_cache.context():
        assert handler.dispatch_data_source(source, context) == {"result": "70"}


@pytest.mark.django_db
def test_context_provider_collects_nested_references_without_evaluating(
    context_options, filter_dashboard
):
    from baserow.contrib.dashboard.data_providers import (
        dashboard_property_data_provider_registry,
    )
    from baserow.core.formula.property_extractor import extract_formula_properties

    _, _, _, source, _, _ = filter_dashboard
    properties = extract_formula_properties(
        [
            BaserowFormulaObject.create(
                f"concat(get('table_context.{source.service.specific.table_id}.field_886.*.value'), "
                f"get('table_context.{source.service.specific.table_id}.field_887.*.value'))"
            ),
            BaserowFormulaObject.create(
                f"get('table_context.{source.service.specific.table_id}.field_888.*.value')",
                mode="raw",
            ),
        ],
        dashboard_property_data_provider_registry,
    )
    assert set(properties[f"table_{source.service.specific.table_id}"]) == {
        "field_886",
        "field_887",
    }


@pytest.mark.django_db
def test_dispatch_validation_uses_non_filter_widget_type_hook(
    data_fixture, monkeypatch
):
    """Runtime input goes through the type hook even for display widgets."""
    from baserow.contrib.dashboard.api.data_sources.serializers import (
        DashboardDispatchSerializer,
    )
    from baserow.contrib.dashboard.widgets.widget_types import SummaryWidgetType

    widget = data_fixture.create_summary_widget()

    def validate_dispatch_data(self, instance, value):
        return {"widget_id": instance.id, "normalized": value.upper()}

    monkeypatch.setattr(
        SummaryWidgetType, "validate_dispatch_data", validate_dispatch_data
    )
    serializer = DashboardDispatchSerializer(
        data={"widget_data": {str(widget.id): "input"}},
        context={"dashboard": widget.dashboard},
    )
    serializer.is_valid(raise_exception=True)
    context = DashboardDispatchContext(
        HttpRequest(), dashboard=widget.dashboard, data=serializer.validated_data
    )
    assert context[f"widget_data.{widget.id}"] == {
        "widget_id": widget.id,
        "normalized": "INPUT",
    }
    assert WidgetDataProviderType().validate_data(context) == {
        str(widget.id): {"widget_id": widget.id, "normalized": "INPUT"}
    }


@pytest.mark.django_db
@pytest.mark.parametrize("value", [123, None, [1, 2]])
def test_internal_dispatch_validates_widget_values_in_provider(filter_dashboard, value):
    """Internal callers cannot bypass type validation by skipping the API serializer."""
    from rest_framework.exceptions import ValidationError

    _, _, dashboard, source, widget, _ = filter_dashboard
    context = DashboardDispatchContext(
        HttpRequest(),
        dashboard=dashboard,
        data={"widget_data": {str(widget.id): value}},
    )
    with pytest.raises(ValidationError):
        DashboardDataSourceHandler().dispatch_data_source(source, context)


@pytest.mark.django_db
def test_public_context_uses_formulas_declared_by_other_widget_types(
    api_client, filter_dashboard, context_options, data_fixture, monkeypatch
):
    """Public properties include formulas from each type, not a text-filter allowlist."""
    from baserow.contrib.dashboard.widgets.widget_types import SummaryWidgetType

    _, _, dashboard, source, _, _ = filter_dashboard
    table = source.service.specific.table
    referenced = data_fixture.create_single_select_field(table=table)
    hidden = data_fixture.create_single_select_field(table=table)
    data_fixture.create_select_option(field=referenced, value="Shared", color="blue")
    data_fixture.create_select_option(field=hidden, value="Unused", color="red")
    monkeypatch.setattr(SummaryWidgetType, "simple_formula_fields", ["description"])
    for _ in range(2):
        data_fixture.create_summary_widget(
            dashboard=dashboard,
            data_source=source,
            description=f"get('table_context.{source.service.specific.table_id}.{referenced.db_column}.*.value')",
        )
    response = api_client.get(
        reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    )
    assert response.status_code == 200
    context = next(
        item for item in response.json()["data_sources"] if item["id"] == source.id
    )["context_data"]
    assert set(context) == {context_options.db_column, referenced.db_column}
    assert context[referenced.db_column][0]["value"] == "Shared"


@pytest.mark.django_db
def test_widget_formula_generator_includes_both_condition_branches(filter_dashboard):
    """Widget-owned extraction sees normal and alternative condition formulas."""
    from copy import deepcopy

    _, _, _, _, widget, _ = filter_dashboard
    group = widget.target_filters[0]["group"]
    widget.target_filters[0]["alternative_group"] = deepcopy(group)
    alternative = BaserowFormulaObject.create("get('widget_data.999')")
    widget.target_filters[0]["alternative_group"]["filters"][0]["value"] = alternative
    formulas = list(widget.get_type().formula_generator(widget))
    assert group["filters"][0]["value"] in formulas
    assert alternative in formulas


@pytest.mark.django_db
@pytest.mark.parametrize("filtered", [True, False])
def test_dispatch_filter_indicator_delegates_to_service_type(
    filter_dashboard, monkeypatch, filtered
):
    """The service type owns filter status, independently of dashboard filter logic."""
    _, _, dashboard, source, _, _ = filter_dashboard
    service_type = source.service.get_type()
    calls = []

    def is_filtered(service, context):
        calls.append((service.id, context.dashboard.id))
        return filtered

    monkeypatch.setattr(service_type, "is_filtered", is_filtered)
    result = DashboardDataSourceHandler().dispatch_data_source(
        source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    )
    assert result.get("_is_filtered", False) is filtered
    assert calls == [(source.service_id, dashboard.id)]


@pytest.mark.django_db
def test_service_filter_status_without_dashboard_runtime_filters(
    filter_dashboard, data_fixture
):
    """Other dispatch contexts use stored conditions when no runtime tree exists."""
    from baserow.core.services.dispatch_context import DispatchContext

    _, _, dashboard, source, _, condition = filter_dashboard
    service = source.service.specific
    context = DispatchContext(workspace=dashboard.workspace)
    assert service.get_type().is_filtered(service, context) is False
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field_id=condition["field"],
        type="equal",
        value=BaserowFormulaObject.create("Alpha", mode="raw"),
    )
    assert service.get_type().is_filtered(service, context) is True


@pytest.mark.django_db
def test_public_property_cache_reuses_widgets_and_invalidates_changes(
    api_client, filter_dashboard, context_options, data_fixture, monkeypatch
):
    """Global entries survive requests but track widget and source configuration edits."""
    from baserow.contrib.dashboard.widgets.widget_types import TextFilterWidgetType

    _, _, dashboard, source, widget, _ = filter_dashboard
    parsed_widgets = []
    original_extract = TextFilterWidgetType.extract_properties

    def extract_properties(self, instance, **kwargs):
        parsed_widgets.append(instance.id)
        return original_extract(self, instance, **kwargs)

    monkeypatch.setattr(TextFilterWidgetType, "extract_properties", extract_properties)
    url = reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    assert api_client.get(url).status_code == 200
    assert api_client.get(url).status_code == 200
    assert parsed_widgets == [widget.id]

    # A different widget gets its own cache entry and does not evict this one.
    summary = SummaryWidget.objects.filter(dashboard=dashboard).first()
    summary.title = "Updated title"
    summary.save(update_fields=["title"])
    assert api_client.get(url).status_code == 200
    assert parsed_widgets == [widget.id]

    field = data_fixture.create_single_select_field(table=source.service.specific.table)
    data_fixture.create_select_option(
        field=field, value="Updated options", color="blue"
    )
    widget.options = BaserowFormulaObject.create(
        f"get('table_context.{source.service.specific.table_id}.{field.db_column}.*.value')"
    )
    widget.save(update_fields=["options"])
    response = api_client.get(url)
    assert response.status_code == 200
    public_source = next(
        item for item in response.json()["data_sources"] if item["id"] == source.id
    )
    assert set(public_source["context_data"]) == {field.db_column}
    assert parsed_widgets == [widget.id, widget.id]

    service = source.service.specific
    source.service = data_fixture.create_local_baserow_list_rows_service(
        table=service.table, integration=service.integration
    )
    source.save(update_fields=["service"])
    response = api_client.get(url)
    assert response.status_code == 200
    public_source = next(
        item for item in response.json()["data_sources"] if item["id"] == source.id
    )
    assert set(public_source["context_data"]) == {field.db_column}
    assert parsed_widgets == [widget.id, widget.id, widget.id]


@pytest.mark.django_db
def test_widget_values_validate_once_per_request(data_fixture, monkeypatch):
    """Equivalent dispatch contexts share validation, while another request starts fresh."""
    from baserow.contrib.dashboard.widgets.widget_types import SummaryWidgetType

    widget = data_fixture.create_summary_widget()
    values = []

    def validate_dispatch_data(self, instance, value):
        values.append(value)
        return value.upper()

    monkeypatch.setattr(
        SummaryWidgetType, "validate_dispatch_data", validate_dispatch_data
    )
    for value in ("first", "second"):
        with local_cache.context():
            for _ in range(2):
                context = DashboardDispatchContext(
                    HttpRequest(),
                    dashboard=widget.dashboard,
                    data={"widget_data": {str(widget.id): value}},
                )
                assert context[f"widget_data.{widget.id}"] == value.upper()
    assert values == ["first", "second"]


@pytest.mark.django_db
@pytest.mark.parametrize("valid", [True, False])
def test_dispatch_validates_every_registered_data_provider(filter_dashboard, valid):
    """New providers can validate their payload without changes to the dispatch handler."""
    from rest_framework.exceptions import ValidationError

    from baserow.contrib.dashboard.data_providers import (
        dashboard_data_provider_type_registry,
    )
    from baserow.core.formula.registries import DataProviderType

    calls = []

    class ExtraProvider(DataProviderType):
        type = "extra_data"

        def validate_data(self, dispatch_context):
            calls.append(dispatch_context.data[self.type])
            if not dispatch_context.data[self.type]:
                raise ValidationError("Invalid extra provider data.")

        def get_data_chunk(self, dispatch_context, path):
            return None

    class DefaultValidationProvider(DataProviderType):
        type = "default_validation"

        def get_data_chunk(self, dispatch_context, path):
            return None

    _, _, dashboard, source, _, _ = filter_dashboard
    registry = dashboard_data_provider_type_registry
    registry.register(ExtraProvider())
    registry.register(DefaultValidationProvider())
    try:
        context = DashboardDispatchContext(
            HttpRequest(), dashboard=dashboard, data={"extra_data": valid}
        )
        if valid:
            assert (
                DashboardDataSourceHandler().dispatch_data_source(source, context)[
                    "result"
                ]
                == "10"
            )
        else:
            with pytest.raises(ValidationError, match="Invalid extra provider data"):
                DashboardDataSourceHandler().dispatch_data_source(source, context)
        assert calls == [valid]
    finally:
        registry.unregister(ExtraProvider.type)
        registry.unregister(DefaultValidationProvider.type)


def test_context_property_extraction_is_independent_of_sources():
    from baserow.contrib.dashboard.data_providers import (
        DashboardTableContextDataProviderType,
    )

    provider = DashboardTableContextDataProviderType()
    assert provider.extract_properties(["123", "field_456", "*", "value"]) == {
        "table_123": ["field_456"]
    }
    assert provider.import_path(
        ["123", "field_456", "*", "value"],
        {
            "database_tables": {123: 789},
            "database_fields": {456: 987},
        },
    ) == ["789", "field_987", "*", "value"]


@pytest.mark.django_db
@pytest.mark.parametrize("create", [False, True])
def test_option_formula_validation_checks_dashboard_ownership(
    api_client, data_fixture, filter_dashboard, context_options, create
):
    """Ownership is checked when saving formulas, rather than during extraction."""
    _, token, dashboard, source, widget, _ = filter_dashboard
    foreign = data_fixture.create_dashboard_local_baserow_list_rows_data_source(
        table=data_fixture.create_database_table()
    )
    url = reverse(
        "api:dashboard:widgets:list" if create else "api:dashboard:widgets:item",
        kwargs={"dashboard_id": dashboard.id} if create else {"widget_id": widget.id},
    )
    request = api_client.post if create else api_client.patch
    for table_id, expected_status in [
        (foreign.service.specific.table_id, 400),
        (999999999, 400),
        (source.service.specific.table_id, 200),
    ]:
        payload = {
            "options": BaserowFormulaObject.create(
                f"get('table_context.{table_id}.{context_options.db_column}.*.value')"
            )
        }
        if create:
            payload.update(type="text_filter", title="Scoped options", mode="dropdown")
        response = request(
            url, payload, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
        )
        assert response.status_code == expected_status, response.json()
        if expected_status == 400:
            assert "options" in response.json().get("detail", response.json())


@pytest.mark.django_db
def test_permanent_and_widget_groups_keep_their_internal_or(
    filter_dashboard, data_fixture
):
    """Intersect independently evaluated OR groups instead of flattening their conditions."""
    _, _, dashboard, source, widget, condition = filter_dashboard
    service = source.service.specific
    service.filter_type = "OR"
    service.save()
    for name in ("Alpha", "Beta"):
        data_fixture.create_local_baserow_table_service_filter(
            service=service,
            field_id=condition["field"],
            type="equal",
            value=BaserowFormulaObject.create(name, mode="raw"),
        )
    group = widget.target_filters[0]["group"]
    group["filter_type"] = "OR"
    group["filters"] = [
        {**condition, "value": BaserowFormulaObject.create("Alpha", mode="raw")},
        {
            "field": service.field_id,
            "type": "higher_than",
            "value": BaserowFormulaObject.create("15", mode="raw"),
        },
    ]
    widget.save()
    assert DashboardDataSourceHandler().dispatch_data_source(
        source, DashboardDispatchContext(HttpRequest(), dashboard=dashboard)
    ) == {"result": "30", "_is_filtered": True}


@pytest.mark.django_db
@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize(
    "field_type,operator,expected",
    [
        ("single_select", "single_select_equal", 20),
        ("single_select", "single_select_not_equal", 50),
        ("single_select", "single_select_is_any_of", 30),
        ("single_select", "single_select_is_none_of", 40),
        ("multiple_select", "multiple_select_has", 30),
        ("multiple_select", "multiple_select_has_not", 40),
    ],
)
def test_dropdown_selection_labels_in_runtime_and_stored_conditions(
    filter_dashboard, data_fixture, stored, field_type, operator, expected
):
    """Formula lists retain quoted labels through both service filter adapters."""
    from decimal import Decimal

    from baserow.contrib.dashboard.widgets.service import WidgetService
    from baserow.contrib.database.fields.handler import FieldHandler

    user, _, dashboard, source, widget, _ = filter_dashboard
    table = source.service.specific.table
    field = FieldHandler().create_field(
        user,
        table,
        field_type,
        name="Category",
        select_options=[
            {"value": "Alpha", "color": "blue"},
            {"value": 'Fruit, "Fresh"', "color": "green"},
            {"value": "Other", "color": "red"},
        ],
    )
    options = list(field.select_options.order_by("id"))
    for row, option in zip(table.get_model().objects.order_by("id"), options):
        RowHandler().update_row(
            user,
            table,
            row,
            values={
                field.db_column: [option.id]
                if field_type == "multiple_select"
                else option.id
            },
        )
    condition = {
        "field": field.id,
        "type": operator,
        "value": BaserowFormulaObject.create(f"get('widget_data.{widget.id}')"),
    }
    links = widget.target_filters
    links[0]["group"]["filters"] = [condition]
    multiple = operator not in ("single_select_equal", "single_select_not_equal")
    WidgetService().update_widget(
        user,
        widget.id,
        mode="dropdown",
        multiple=multiple,
        default_value=[] if multiple else "",
        options=BaserowFormulaObject.create(
            f"get('table_context.{source.service.specific.table_id}.{field.db_column}.*.value')"
        ),
        target_filters=[] if stored else links,
    )
    if stored:
        data_fixture.create_local_baserow_table_service_filter(
            service=source.service.specific,
            field=field,
            type=operator,
            value=condition["value"],
        )
    selection = ["Alpha", 'Fruit, "Fresh"'] if multiple else 'Fruit, "Fresh"'
    request = HttpRequest()
    request.user = user
    with local_cache.context():
        context = DashboardDispatchContext(
            request,
            workspace=dashboard.workspace,
            dashboard=dashboard,
            data={"widget_data": {str(widget.id): selection}},
        )
        result = DashboardDataSourceHandler().dispatch_data_source(source, context)
    assert Decimal(str(result["result"])) == expected


def dispatch_with(source, dashboard, widget, value):
    with local_cache.context():
        return DashboardDataSourceHandler().dispatch_data_source(
            source,
            DashboardDispatchContext(
                HttpRequest(),
                dashboard=dashboard,
                data={"widget_data": {str(widget.id): value}},
            ),
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operator,expected",
    [
        # Rows: Alpha 10, Beta 20, " " 40.
        ("contains", "30"),
        ("contains_word", "30"),
        ("contains_not", "40"),
        ("doesnt_contain_word", "40"),
        ("equal", "30"),
        ("not_equal", "40"),
    ],
)
def test_multiple_dropdown_applies_every_operator_per_value(
    filter_dashboard, operator, expected
):
    _, _, dashboard, source, widget, _ = filter_dashboard
    widget.mode = "dropdown"
    widget.multiple = True
    widget.default_value = []
    link = widget.target_filters[0]
    link["group"]["filters"][0]["type"] = operator
    widget.target_filters = [link]
    widget.save()

    assert dispatch_with(source, dashboard, widget, ["Alpha", "Beta"]) == {
        "result": expected,
        "_is_filtered": True,
    }


@pytest.mark.django_db
def test_text_filter_default_value_is_bounded(data_fixture, filter_dashboard):
    from rest_framework.exceptions import ValidationError

    from baserow.contrib.dashboard.widgets.service import WidgetService

    user, _, dashboard, _, _, _ = filter_dashboard
    for default_value in [["a"] * 101, "x" * 1001]:
        with pytest.raises(ValidationError):
            WidgetService().create_widget(
                user,
                "text_filter",
                dashboard.id,
                mode="dropdown",
                multiple=True,
                default_value=default_value,
            )


@pytest.mark.django_db
def test_conditions_on_a_trashed_field_are_skipped_until_restored(
    api_client, filter_dashboard
):
    from baserow.contrib.database.fields.handler import FieldHandler
    from baserow.contrib.database.fields.models import Field

    user, token, dashboard, source, widget, condition = filter_dashboard
    field = Field.objects.get(id=condition["field"])
    FieldHandler().delete_field(user, field)

    # The target still renders, without the unavailable condition.
    assert dispatch_with(source, dashboard, widget, "Alpha") == {"result": "70"}
    # The configuration returned by the API can still be saved as it is.
    widget.refresh_from_db()
    response = api_client.patch(
        reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id}),
        {
            "type": "text_filter",
            "title": "Renamed",
            "target_filters": widget.target_filters,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()

    TrashHandler.restore_item(user, "field", field.id)
    assert dispatch_with(source, dashboard, widget, "Alpha") == {
        "result": "10",
        "_is_filtered": True,
    }


@pytest.mark.django_db
def test_import_without_the_database_keeps_conditions_inactive(
    data_fixture, filter_dashboard
):
    """A dashboard imported without its tables keeps conditions it can't apply."""
    from baserow.core.handler import CoreHandler

    user, _, dashboard, _, _, _ = filter_dashboard
    other_workspace = data_fixture.create_workspace(user=user)
    config = ImportExportConfig(include_permission_data=False)
    exported = [DashboardApplicationType().export_serialized(dashboard, config)]
    applications, _ = CoreHandler().import_applications_to_workspace(
        other_workspace, exported, None, config
    )

    copied_widget = TextFilterWidget.objects.get(dashboard=applications[0])
    condition = copied_widget.target_filters[0]["group"]["filters"][0]
    assert condition["field"] == 0
    # Its widget reference points at the imported filter, not the original one.
    assert condition["value"]["formula"] == f"get('widget_data.{copied_widget.id}')"


@pytest.mark.django_db
def test_target_filters_only_store_known_attributes(api_client, filter_dashboard):
    _, token, _, _, widget, _ = filter_dashboard
    link = widget.target_filters[0]
    link["junk"] = "x"
    link["group"]["junk"] = "x"
    link["group"]["filters"][0]["junk"] = "x"
    link["group"]["filters"][0]["id"] = "01HCONDITION"
    link["group"]["filter_groups"] = [
        {"id": "child", "filter_type": "OR", "parent_group": None, "junk": "x"}
    ]

    response = api_client.patch(
        reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id}),
        {"type": "text_filter", "target_filters": [link]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    saved = response.json()["target_filters"][0]
    assert "junk" not in saved
    assert "junk" not in saved["group"]
    assert "junk" not in saved["group"]["filter_groups"][0]
    assert "junk" not in saved["group"]["filters"][0]
    # The attributes clients rely on are kept.
    assert saved["group"]["filters"][0]["id"] == "01HCONDITION"
    assert saved["group"]["filter_groups"][0]["filter_type"] == "OR"


@pytest.mark.django_db
def test_import_drops_links_to_targets_missing_from_the_export(filter_dashboard):
    _, _, dashboard, _, widget, _ = filter_dashboard
    app_type = DashboardApplicationType()
    config = ImportExportConfig(include_permission_data=True)
    serialized = app_type.export_serialized(dashboard, config)
    exported_filter = next(
        item for item in serialized["widgets"] if item["id"] == widget.id
    )
    stale_link = {**exported_filter["target_filters"][0], "target_widget_id": 99999999}
    exported_filter["target_filters"].append(stale_link)

    copied = app_type.import_serialized(dashboard.workspace, serialized, config, {})

    copied_widget = TextFilterWidget.objects.get(dashboard=copied)
    target = SummaryWidget.objects.get(dashboard=copied)
    assert [link["target_widget_id"] for link in copied_widget.target_filters] == [
        target.id
    ]


def patch_target_filters(api_client, token, widget, links):
    return api_client.patch(
        reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id}),
        {"type": "text_filter", "target_filters": links},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
def test_target_filter_group_without_conditions_key(api_client, filter_dashboard):
    _, token, _, _, widget, _ = filter_dashboard
    link = widget.target_filters[0]
    link["group"] = {"filter_type": "AND", "filter_groups": []}

    response = patch_target_filters(api_client, token, widget, [link])

    assert response.status_code == 200, response.json()
    assert response.json()["target_filters"][0]["group"]["filters"] == []


@pytest.mark.django_db
def test_conditions_on_deleted_fields_are_kept_inactive(api_client, filter_dashboard):
    _, token, _, _, widget, _ = filter_dashboard
    link = widget.target_filters[0]
    link["group"]["filters"][0]["field"] = 99999999

    response = patch_target_filters(api_client, token, widget, [link])

    assert response.status_code == 200, response.json()
    condition = response.json()["target_filters"][0]["group"]["filters"][0]
    assert condition["field"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "invalid", [{"type": "no_such_type"}, {"group": "unknown-group"}]
)
def test_conditions_on_unavailable_fields_are_still_validated(
    api_client, filter_dashboard, invalid
):
    _, token, _, _, widget, _ = filter_dashboard
    link = widget.target_filters[0]
    link["group"]["filters"][0].update({"field": 0, **invalid})

    response = patch_target_filters(api_client, token, widget, [link])

    assert response.status_code == 400, response.json()


@pytest.mark.django_db
def test_table_options_survive_original_widget_deletion(
    api_client, data_fixture, filter_dashboard, context_options
):
    """Cached public options follow the table after their original source is trashed."""
    _, _, dashboard, source, widget, _ = filter_dashboard
    table = source.service.specific.table
    replacement = data_fixture.create_dashboard_local_baserow_list_rows_data_source(
        dashboard=dashboard,
        table=table,
        integration=source.service.specific.integration,
    )
    SummaryWidget.objects.create(
        dashboard=dashboard, title="Remaining", data_source=replacement
    )
    url = reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    assert api_client.get(url).status_code == 200  # Warm the property cache.
    original = SummaryWidget.objects.get(dashboard=dashboard, data_source=source)
    TrashHandler.trash(None, dashboard.workspace, dashboard, original)
    response = api_client.get(url)
    assert response.status_code == 200
    sources = response.json()["data_sources"]
    assert all(item["id"] != source.id for item in sources)
    remaining = next(item for item in sources if item["id"] == replacement.id)
    assert remaining["context_table_id"] == table.id
    assert [
        item["value"] for item in remaining["context_data"][context_options.db_column]
    ] == ["Europe", "Americas"]
    assert (
        widget.options["formula"]
        == f"get('table_context.{table.id}.{context_options.db_column}.*.value')"
    )


@pytest.mark.django_db
def test_raw_option_paths_validate_and_remap(
    api_client, filter_dashboard, context_options
):
    """Raw paths respect dashboard scope and use provider remapping on import."""
    from baserow.contrib.dashboard.widgets.widget_types import TextFilterWidgetType

    _, token, _, source, widget, _ = filter_dashboard
    table_id = source.service.specific.table_id
    options = BaserowFormulaObject.create(
        f"table_context.{table_id}.field_{context_options.id}", mode="raw"
    )
    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    response = api_client.patch(url, {"options": options}, format="json", **headers)
    assert response.status_code == 200
    widget.refresh_from_db()
    assert widget.options == options
    assert widget.get_type().extract_properties(widget) == {
        f"table_{table_id}": [f"field_{context_options.id}"]
    }
    for invalid in [
        "table_context.invalid.field_1",
        f"table_context.{table_id}.field_1.*.value",
        "table_context.999999.field_1",
    ]:
        assert (
            api_client.patch(
                url,
                {"options": BaserowFormulaObject.create(invalid, mode="raw")},
                format="json",
                **headers,
            ).status_code
            == 400
        )
    TextFilterWidgetType().after_import(
        widget,
        {
            "database_tables": {table_id: 12345},
            "database_fields": {context_options.id: 67890},
        },
    )
    assert widget.options == BaserowFormulaObject.create(
        "table_context.12345.field_67890", mode="raw"
    )


@pytest.mark.django_db
def test_raw_options_survive_dashboard_duplication_and_remap_on_import(
    data_fixture, filter_dashboard, context_options
):
    """Duplication retains external references; import remaps copied table fields."""
    from baserow.core.handler import CoreHandler

    user, _, dashboard, source, widget, _ = filter_dashboard
    original_table = source.service.specific.table
    widget.options = BaserowFormulaObject.create(
        f"table_context.{original_table.id}.{context_options.db_column}", mode="raw"
    )
    widget.save()
    duplicate = CoreHandler().duplicate_application(user, dashboard)
    assert TextFilterWidget.objects.get(dashboard=duplicate).options == widget.options

    table = data_fixture.create_database_table(database=original_table.database)
    field = data_fixture.create_single_select_field(table=table)
    config = ImportExportConfig(include_permission_data=True)
    app_type = DashboardApplicationType()
    copied = app_type.import_serialized(
        dashboard.workspace,
        app_type.export_serialized(dashboard, config),
        config,
        {
            "database_tables": {original_table.id: table.id},
            "database_fields": {context_options.id: field.id},
        },
    )
    copied_widget = TextFilterWidget.objects.get(dashboard=copied)
    assert copied_widget.options == BaserowFormulaObject.create(
        f"table_context.{table.id}.{field.db_column}", mode="raw"
    )
    assert copied_widget.get_type().extract_properties(copied_widget) == {
        f"table_{table.id}": [field.db_column]
    }


@pytest.mark.django_db
def test_date_widget_limits_normal_conditions_only(
    api_client, filter_dashboard, data_fixture
):
    _, token, dashboard, source, text_filter, condition = filter_dashboard
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    created = api_client.post(
        reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id}),
        {"type": "date_filter", "title": "Order date"},
        format="json",
        **headers,
    )
    assert created.status_code == 200, created.json()
    url = reverse(
        "api:dashboard:widgets:item", kwargs={"widget_id": created.json()["id"]}
    )
    target_id = text_filter.target_filters[0]["target_widget_id"]
    date_field = data_fixture.create_date_field(table=source.service.specific.table)
    for field, comparison in [
        (condition["field"], "contains"),
        (date_field.id, "date_is_within"),
    ]:
        group = {
            "filter_type": "AND",
            "filter_groups": [
                {"id": "nested", "parent_group": None, "filter_type": "OR"}
            ],
            "filters": [
                {
                    "group": "nested",
                    "field": field,
                    "type": comparison,
                    "value": BaserowFormulaObject.create("", mode="raw"),
                }
            ],
        }
        link = {"target_widget_id": target_id, "group": group}
        response = api_client.patch(
            url, {"target_filters": [link]}, format="json", **headers
        )
        assert response.status_code == 400, response.json()
        link.update(
            group={"filter_type": "AND", "filters": []},
            empty_behavior="apply_alternative",
            alternative_group=group,
        )
        response = api_client.patch(
            url, {"target_filters": [link]}, format="json", **headers
        )
        assert response.status_code == 200, response.json()
