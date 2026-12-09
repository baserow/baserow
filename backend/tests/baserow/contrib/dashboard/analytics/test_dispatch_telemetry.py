from unittest.mock import patch

import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.status import HTTP_200_OK

from baserow.contrib.dashboard.data_sources.exceptions import (
    DashboardDataSourceImproperlyConfigured,
)
from baserow.contrib.dashboard.data_sources.telemetry import outcome_for
from baserow.contrib.dashboard.widgets.exceptions import InvalidDashboardFilterValue
from baserow.core.exceptions import PermissionException
from baserow.core.services.exceptions import (
    DoesNotExist,
    InvalidContextContentDispatchException,
    PermissionDeniedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from tests.baserow.contrib.dashboard.api.public.test_public_dashboard_views import (
    authenticated_dispatch_url,
    create_shared_dashboard,
    public_dispatch_url,
)

TELEMETRY = "baserow.contrib.dashboard.data_sources.telemetry."


@pytest.fixture
def otel():
    with (
        patch(TELEMETRY + "dashboard_data_source_dispatch_counter") as counter,
        patch(TELEMETRY + "dashboard_data_source_dispatch_duration") as duration,
    ):
        yield counter, duration


@pytest.mark.django_db
def test_dispatches_are_recorded_in_opentelemetry_only(
    api_client, data_fixture, posthog_events, otel
):
    counter, duration = otel
    user, token = data_fixture.create_user_and_token()
    dashboard, data_source, _ = create_shared_dashboard(data_fixture, user, public=True)

    response = api_client.post(
        authenticated_dispatch_url(data_source.id),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    response = api_client.post(
        public_dispatch_url(dashboard.slug, data_source.id), {}, format="json"
    )
    assert response.status_code == HTTP_200_OK, response.json()

    attributes = {
        "service_type": "local_baserow_aggregate_rows",
        "outcome": "completed",
    }
    assert [call.args for call in counter.add.call_args_list] == [
        (1, {**attributes, "is_public": False}),
        (1, {**attributes, "is_public": True}),
    ]
    assert [call.args[1] for call in duration.record.call_args_list] == [
        {**attributes, "is_public": False},
        {**attributes, "is_public": True},
    ]
    assert posthog_events == []


@pytest.mark.django_db
def test_refused_dispatch_is_recorded_as_denied(api_client, data_fixture, otel):
    counter, _ = otel
    owner = data_fixture.create_user()
    _, token = data_fixture.create_user_and_token()
    _, data_source, _ = create_shared_dashboard(data_fixture, owner)

    api_client.post(
        authenticated_dispatch_url(data_source.id),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    counter.add.assert_called_once()
    assert counter.add.call_args.args[1]["outcome"] == "denied"


@pytest.mark.django_db
def test_dispatch_is_not_failed_by_its_metrics(api_client, data_fixture):
    user = data_fixture.create_user()
    dashboard, data_source, _ = create_shared_dashboard(data_fixture, user, public=True)

    with patch(
        TELEMETRY + "dashboard_data_source_dispatch_counter.add",
        side_effect=RuntimeError("metrics are down"),
    ):
        response = api_client.post(
            public_dispatch_url(dashboard.slug, data_source.id), {}, format="json"
        )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {"result": "60"}


@pytest.mark.parametrize(
    "exc,outcome",
    [
        (PermissionDeniedDispatchException(), "denied"),
        (PermissionException(), "denied"),
        (DashboardDataSourceImproperlyConfigured(), "misconfigured"),
        (ServiceImproperlyConfiguredDispatchException(), "misconfigured"),
        (InvalidDashboardFilterValue("bad"), "invalid_input"),
        (ValidationError("bad"), "invalid_input"),
        (InvalidContextContentDispatchException(), "invalid_input"),
        (UnexpectedDispatchException(), "failed"),
        (DoesNotExist(), "failed"),
        (RuntimeError(), "error"),
    ],
)
def test_outcome_for(exc, outcome):
    assert outcome_for(exc) == outcome
