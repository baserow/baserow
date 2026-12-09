import json

from django.urls import reverse

import pytest
from rest_framework.exceptions import ValidationError

from baserow.contrib.dashboard.application_types import DashboardApplicationType
from baserow.contrib.dashboard.widgets.actions import UpdateWidgetActionType
from baserow.contrib.dashboard.widgets.models import SummaryWidget
from baserow.contrib.dashboard.widgets.service import WidgetService
from baserow.contrib.database.rows.handler import RowHandler
from baserow.core.action.handler import ActionHandler
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.formula import BaserowFormulaObject
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig
from baserow.test_utils.helpers import assert_undo_redo_actions_are_valid


@pytest.mark.django_db
@pytest.mark.parametrize(
    "settings,mode,end",
    [
        ({}, "date", None),
        ({"mode": "range", "default_end_date": "2028-03-01"}, "range", "2028-03-01"),
    ],
)
def test_date_filter_default_and_export(api_client, data_fixture, settings, mode, end):
    user, token = data_fixture.create_user_and_token()
    dashboard = data_fixture.create_dashboard_application(user=user, public=True)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    url = reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id})
    response = api_client.post(
        url,
        {
            "type": "date_filter",
            "title": "Order date",
            "default_value": "2028-02-29",
            "date_format": "EU",
            **settings,
        },
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    widget = response.json()
    assert widget["default_value"] == "2028-02-29"
    assert widget["date_format"] == "EU"
    assert widget["mode"] == mode
    assert widget["default_end_date"] == end
    assert widget["target_filters"] == []
    config = ImportExportConfig(include_permission_data=True)
    exported = json.loads(
        json.dumps(DashboardApplicationType().export_serialized(dashboard, config))
    )
    assert exported["widgets"][0]["default_value"] == "2028-02-29"
    assert exported["widgets"][0]["date_format"] == "EU"
    assert exported["widgets"][0]["mode"] == mode
    assert exported["widgets"][0]["default_end_date"] == end
    imported = DashboardApplicationType().import_serialized(
        dashboard.workspace, exported, config, id_mapping={}
    )
    duplicate = CoreHandler().duplicate_application(user, dashboard)
    for copy in (imported, duplicate):
        copied_widgets = api_client.get(
            reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": copy.id}),
            **headers,
        )
        assert copied_widgets.status_code == 200, copied_widgets.json()
        assert copied_widgets.json()[0]["default_value"] == "2028-02-29"
        assert copied_widgets.json()[0]["date_format"] == "EU"
        assert copied_widgets.json()[0]["mode"] == mode
        assert copied_widgets.json()[0]["default_end_date"] == end
    public = api_client.get(
        reverse("api:dashboard:public:info", kwargs={"slug": dashboard.slug})
    )
    assert public.status_code == 200, public.json()
    assert public.json()["widgets"][0]["default_value"] == "2028-02-29"
    assert public.json()["widgets"][0]["date_format"] == "EU"
    assert public.json()["widgets"][0]["mode"] == mode
    assert public.json()["widgets"][0]["default_end_date"] == end
    assert public.json()["widgets"][0]["target_widget_ids"] == []
    detail = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget["id"]})
    response = api_client.patch(
        detail, {"date_format": "invalid"}, format="json", **headers
    )
    assert response.status_code == 400
    assert response.json()["detail"]["date_format"][0]["code"] == "invalid_choice"
    assert (
        api_client.patch(
            detail, {"default_value": "2027-02-29"}, format="json", **headers
        ).status_code
        == 400
    )
    response = api_client.patch(
        detail,
        {"default_value": None, "default_end_date": None},
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    assert response.json()["default_value"] is None


@pytest.mark.django_db
def test_import_date_filter_without_date_format(data_fixture):
    user = data_fixture.create_user()
    dashboard = data_fixture.create_dashboard_application(user=user)
    widget = WidgetService().create_widget(
        user, "date_filter", dashboard.id, title="Order date"
    )
    assert widget.date_format == "ISO"
    config = ImportExportConfig(include_permission_data=True)
    exported = DashboardApplicationType().export_serialized(dashboard, config)
    del exported["widgets"][0]["mode"]
    del exported["widgets"][0]["default_end_date"]
    del exported["widgets"][0]["date_format"]
    imported = DashboardApplicationType().import_serialized(
        dashboard.workspace, exported, config, id_mapping={}
    )
    imported_widget = imported.widget_set.get().specific
    assert imported_widget.mode == "date"
    assert imported_widget.default_end_date is None
    assert imported_widget.date_format == "ISO"


@pytest.mark.django_db
def test_import_rejects_incomplete_range_default(data_fixture):
    user = data_fixture.create_user()
    dashboard = data_fixture.create_dashboard_application(user=user)
    WidgetService().create_widget(
        user, "date_filter", dashboard.id, title="Order dates"
    )
    config = ImportExportConfig(include_permission_data=True)
    exported = DashboardApplicationType().export_serialized(dashboard, config)
    exported["widgets"][0].update(mode="range", default_value="2028-02-29")
    with pytest.raises(ValidationError):
        DashboardApplicationType().import_serialized(
            dashboard.workspace, exported, config, id_mapping={}
        )


@pytest.mark.django_db
@pytest.mark.parametrize("public", [True, False])
@pytest.mark.parametrize(
    "viewer_timezone,field_timezone,expected",
    [
        ("America/New_York", None, "22"),
        ("America/New_York", "UTC", "19"),
        ("+05:45", None, "51"),
        ("-04:30", None, "16"),
    ],
)
def test_filter_orders_by_local_day(
    api_client, data_fixture, public, viewer_timezone, field_timezone, expected
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    table = data_fixture.create_database_table(
        database=data_fixture.create_database_application(workspace=workspace)
    )
    ordered_on = data_fixture.create_date_field(
        table=table, date_include_time=True, date_force_timezone=field_timezone
    )
    amount = data_fixture.create_number_field(table=table)
    # New York's November 1 is 25 hours long when daylight saving time ends.
    RowHandler().create_rows(
        user,
        table,
        [
            {ordered_on.db_column: when, amount.db_column: price}
            for when, price in [
                ("2026-10-31T18:14:59Z", 64),
                ("2026-10-31T18:15:00Z", 32),
                ("2026-11-01T03:59:59Z", 1),
                ("2026-11-01T04:00:00Z", 2),
                ("2026-11-01T04:30:00Z", 16),
                ("2026-11-02T04:59:59Z", 4),
                ("2026-11-02T05:00:00Z", 8),
            ]
        ],
    )
    dashboard = data_fixture.create_dashboard_application(
        workspace=workspace, public=True
    )
    integration = data_fixture.create_local_baserow_integration(
        authorized_user=user, application=dashboard
    )
    source = data_fixture.create_dashboard_local_baserow_aggregate_rows_data_source(
        dashboard=dashboard,
        service=data_fixture.create_local_baserow_aggregate_rows_service(
            integration=integration, table=table, field=amount, aggregation_type="sum"
        ),
    )
    target = SummaryWidget.objects.create(
        dashboard=dashboard, title="Sales", data_source=source
    )
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    widgets_url = reverse(
        "api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id}
    )
    response = api_client.post(
        widgets_url,
        {
            "type": "date_filter",
            "title": "Order date",
            "default_value": "2026-11-01",
            "date_format": "US",
        },
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    widget_id = response.json()["id"]
    condition = {
        "field": ordered_on.id,
        "type": "date_is",
        "value": BaserowFormulaObject.create(f"get('widget_data.{widget_id}')"),
    }
    group = {"filter_type": "AND", "filters": [condition]}
    target_link = {
        "target_widget_id": target.id,
        "group": group,
        "empty_behavior": "apply_alternative",
        "alternative_group": {
            **group,
            "filters": [
                {
                    **condition,
                    "value": BaserowFormulaObject.create(
                        # A saved formula keeps its own default timezone even if
                        # this request also supplies a viewer's calendar timezone.
                        "concat('UTC?', datetime_format('2026-11-02T01:00:00Z', "
                        "'YYYY-MM-DD'), '?exact_date')",
                        mode="advanced",
                    ),
                }
            ],
        },
    }
    response = api_client.patch(
        reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget_id}),
        {"target_filters": [target_link]},
        format="json",
        **headers,
    )
    assert response.status_code == 200, response.json()
    dispatch_url = reverse(
        "api:dashboard:public:data_source_dispatch"
        if public
        else "api:dashboard:data_sources:dispatch",
        kwargs={"slug": dashboard.slug, "data_source_id": source.id}
        if public
        else {"data_source_id": source.id},
    )
    dispatch_headers = {} if public else headers
    for widget_data, total in [
        ({}, expected),
        ({str(widget_id): "2026-11-01"}, expected),
        ({str(widget_id): ""}, "12"),
    ]:
        response = api_client.post(
            dispatch_url,
            {"widget_data": widget_data, "timezone": viewer_timezone},
            format="json",
            **dispatch_headers,
        )
        assert response.status_code == 200, response.json()
        assert response.json()["result"] == total
    for invalid in ["2026-02-29", "20261101", ["2026-11-01"], 0]:
        response = api_client.post(
            dispatch_url,
            {"widget_data": {str(widget_id): invalid}},
            format="json",
            **dispatch_headers,
        )
        assert response.status_code == 400, response.json()


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_change_and_undo_date_filter_default(data_fixture):
    user = data_fixture.create_user(session_id="date-default")
    dashboard = data_fixture.create_dashboard_application(user=user)
    widget = WidgetService().create_widget(
        user, "date_filter", dashboard.id, title="Order date"
    )
    UpdateWidgetActionType.do(
        user,
        widget.id,
        "date_filter",
        {"default_value": "2028-02-29", "date_format": "US"},
    )
    scopes = [ApplicationActionScopeType.value(application_id=dashboard.id)]
    undone = ActionHandler.undo(user, scopes, "date-default")
    assert_undo_redo_actions_are_valid(undone, [UpdateWidgetActionType])
    widget.refresh_from_db()
    assert widget.default_value is None
    assert widget.date_format == "ISO"
    redone = ActionHandler.redo(user, scopes, "date-default")
    assert_undo_redo_actions_are_valid(redone, [UpdateWidgetActionType])
    widget.refresh_from_db()
    assert widget.default_value.isoformat() == "2028-02-29"
    assert widget.date_format == "US"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "settings",
    [
        {"mode": "range", "default_value": "2028-02-29"},
        {"mode": "range", "default_end_date": "2028-02-29"},
        {
            "mode": "range",
            "default_value": "2028-03-01",
            "default_end_date": "2028-02-29",
        },
        {"mode": "date", "default_end_date": "2028-02-29"},
    ],
)
def test_reject_invalid_date_filter_defaults(api_client, data_fixture, settings):
    user, token = data_fixture.create_user_and_token()
    dashboard = data_fixture.create_dashboard_application(user=user)
    response = api_client.post(
        reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id}),
        {"type": "date_filter", "title": "Order date", **settings},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 400, response.json()
