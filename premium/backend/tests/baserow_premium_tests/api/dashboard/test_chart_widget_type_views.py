from django.test.utils import override_settings

import pytest
from rest_framework.reverse import reverse
from rest_framework.status import HTTP_200_OK

from baserow.test_utils.helpers import AnyInt
from baserow_premium.api.fields.exceptions import HTTP_400_BAD_REQUEST
from baserow_premium.dashboard.widgets.models import ChartSeriesConfig
from baserow_premium.integrations.local_baserow.models import (
    LocalBaserowTableServiceAggregationSeries,
)

CHART_GRID_LAYOUT = {
    "default_width": 6,
    "default_height": 9,
    "min_width": 3,
    "min_height": 8,
    "max_width": 6,
    "max_height": 16,
}


def chart_grid_fields(width=6, height=9):
    return {
        "grid_x": 0,
        "grid_y": 0,
        "grid_width": width,
        "grid_height": height,
        "grid_layout": CHART_GRID_LAYOUT,
    }


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_create_chart_widget(api_client, premium_data_fixture):
    user, token = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True
    )
    dashboard = premium_data_fixture.create_dashboard_application(user=user)

    url = reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id})
    response = api_client.post(
        url,
        {
            "title": "Title",
            "description": "Description",
            "type": "chart",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json == {
        "id": AnyInt(),
        "title": "Title",
        "description": "Description",
        "data_source_id": AnyInt(),
        "dashboard_id": dashboard.id,
        "order": "1.00000000000000000000",
        "type": "chart",
        **chart_grid_fields(),
        "series_config": [],
        "default_series_chart_type": "BAR",
    }


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_create_chart_widget_default_line(api_client, premium_data_fixture):
    user, token = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True
    )
    dashboard = premium_data_fixture.create_dashboard_application(user=user)

    url = reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id})
    response = api_client.post(
        url,
        {
            "title": "Title",
            "description": "Description",
            "type": "chart",
            "default_series_chart_type": "LINE",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json == {
        "id": AnyInt(),
        "title": "Title",
        "description": "Description",
        "data_source_id": AnyInt(),
        "dashboard_id": dashboard.id,
        "order": "1.00000000000000000000",
        "type": "chart",
        **chart_grid_fields(),
        "series_config": [],
        "default_series_chart_type": "LINE",
    }


@pytest.mark.django_db
def test_get_widgets_with_chart_widget(api_client, premium_data_fixture):
    user, token = premium_data_fixture.create_user_and_token()
    workspace = premium_data_fixture.create_workspace(user=user)
    dashboard = premium_data_fixture.create_dashboard_application(user=user)
    data_source = premium_data_fixture.create_dashboard_local_baserow_grouped_aggregate_rows_data_source(
        dashboard=dashboard, name="Name 1"
    )
    service = data_source.service
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_number_field(table=table)
    series_1 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="min", order=1
    )
    series_2 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="max", order=1
    )
    widget = premium_data_fixture.create_chart_widget(
        dashboard=dashboard,
        data_source=data_source,
        title="Widget 1",
        description="Description 1",
    )
    ChartSeriesConfig.objects.create(
        widget=widget, series=series_1, series_chart_type="BAR"
    )
    ChartSeriesConfig.objects.create(
        widget=widget, series=series_2, series_chart_type="LINE"
    )

    url = reverse("api:dashboard:widgets:list", kwargs={"dashboard_id": dashboard.id})
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response_json == [
        {
            "id": widget.id,
            "title": "Widget 1",
            "description": "Description 1",
            "dashboard_id": dashboard.id,
            "data_source_id": data_source.id,
            "order": "1.00000000000000000000",
            "type": "chart",
            **chart_grid_fields(),
            "series_config": [
                {
                    "series_id": series_1.id,
                    "series_chart_type": "BAR",
                },
                {
                    "series_id": series_2.id,
                    "series_chart_type": "LINE",
                },
            ],
            "default_series_chart_type": "BAR",
        },
    ]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_update_chart_widget_series_config(api_client, premium_data_fixture):
    user, token = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True
    )
    workspace = premium_data_fixture.create_workspace(user=user)
    dashboard = premium_data_fixture.create_dashboard_application(user=user)
    data_source = premium_data_fixture.create_dashboard_local_baserow_grouped_aggregate_rows_data_source(
        dashboard=dashboard, name="Name 1"
    )
    service = data_source.service
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_number_field(table=table)
    series_1 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="min", order=1
    )
    series_2 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="max", order=1
    )
    widget = premium_data_fixture.create_chart_widget(
        dashboard=dashboard,
        data_source=data_source,
        title="Widget 1",
        description="Description 1",
    )

    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    response = api_client.patch(
        url,
        {
            "series_config": [
                {
                    "series_id": series_1.id,
                    "series_chart_type": "LINE",
                },
                {
                    "series_id": series_2.id,
                    "series_chart_type": "BAR",
                },
            ]
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["series_config"] == [
        {"series_chart_type": "LINE", "series_id": series_1.id},
        {"series_chart_type": "BAR", "series_id": series_2.id},
    ]

    assert ChartSeriesConfig.objects.filter(widget=widget).count() == 2


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_update_chart_widget_series_config_invalid_series_id(
    api_client, premium_data_fixture
):
    user, token = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True
    )
    dashboard = premium_data_fixture.create_dashboard_application(user=user)
    data_source = premium_data_fixture.create_dashboard_local_baserow_grouped_aggregate_rows_data_source(
        dashboard=dashboard, name="Name 1"
    )
    widget = premium_data_fixture.create_chart_widget(
        dashboard=dashboard,
        data_source=data_source,
        title="Widget 1",
        description="Description 1",
    )

    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    response = api_client.patch(
        url,
        {
            "series_config": [
                {
                    "series_id": 0,
                    "series_chart_type": "LINE",
                },
            ]
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response_json == {
        "detail": "The requested configuration is not allowed.",
        "error": "ERROR_WIDGET_IMPROPERLY_CONFIGURED",
    }


@pytest.mark.django_db
def test_update_widget_preserve_chart_config(api_client, premium_data_fixture):
    user, token = premium_data_fixture.create_user_and_token()
    workspace = premium_data_fixture.create_workspace(user=user)
    dashboard = premium_data_fixture.create_dashboard_application(user=user)
    data_source = premium_data_fixture.create_dashboard_local_baserow_grouped_aggregate_rows_data_source(
        dashboard=dashboard, name="Name 1"
    )
    service = data_source.service
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_number_field(table=table)
    series_1 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="min", order=1
    )
    series_2 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="max", order=1
    )
    widget = premium_data_fixture.create_chart_widget(
        dashboard=dashboard,
        data_source=data_source,
        title="Widget 1",
        description="Description 1",
    )
    ChartSeriesConfig.objects.create(
        widget=widget, series=series_1, series_chart_type="BAR"
    )
    ChartSeriesConfig.objects.create(
        widget=widget, series=series_2, series_chart_type="LINE"
    )

    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    response = api_client.patch(
        url,
        {
            "title": "Title changed"
            # series_config is not modified here
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response_json == {
        "id": widget.id,
        "title": "Title changed",
        "description": "Description 1",
        "dashboard_id": dashboard.id,
        "data_source_id": data_source.id,
        "order": "1.00000000000000000000",
        "type": "chart",
        **chart_grid_fields(),
        "series_config": [
            {
                "series_id": series_1.id,
                "series_chart_type": "BAR",
            },
            {
                "series_id": series_2.id,
                "series_chart_type": "LINE",
            },
        ],
        "default_series_chart_type": "BAR",
    }


@pytest.mark.django_db
def test_update_chart_widget_series_config_without_series_chart_type(
    api_client, premium_data_fixture
):
    user, token = premium_data_fixture.create_user_and_token(
        has_active_premium_license=True
    )
    workspace = premium_data_fixture.create_workspace(user=user)
    dashboard = premium_data_fixture.create_dashboard_application(user=user)
    data_source = premium_data_fixture.create_dashboard_local_baserow_grouped_aggregate_rows_data_source(
        dashboard=dashboard, name="Name 1"
    )
    service = data_source.service
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_number_field(table=table)
    series_1 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="min", order=1
    )
    series_2 = LocalBaserowTableServiceAggregationSeries.objects.create(
        service=service, field=field, aggregation_type="max", order=2
    )
    widget = premium_data_fixture.create_chart_widget(
        dashboard=dashboard,
        data_source=data_source,
        default_series_chart_type="LINE",
    )
    ChartSeriesConfig.objects.create(
        widget=widget, series=series_1, series_chart_type="BAR"
    )

    url = reverse("api:dashboard:widgets:item", kwargs={"widget_id": widget.id})
    response = api_client.patch(
        url,
        {
            "title": "Widget",
            "series_config": [
                {"series_id": series_1.id},
                {"series_id": series_2.id},
            ],
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    # The configured series keeps its type, the new one takes the widget's.
    assert response_json["series_config"] == [
        {"series_chart_type": "BAR", "series_id": series_1.id},
        {"series_chart_type": "LINE", "series_id": series_2.id},
    ]
