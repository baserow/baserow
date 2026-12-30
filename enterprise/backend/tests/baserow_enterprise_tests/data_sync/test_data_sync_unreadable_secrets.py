from datetime import time
from unittest.mock import Mock, patch

from django.conf import settings

import pytest
import responses

from baserow.contrib.database.data_sync.exceptions import SyncError
from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.models import (
    ICalCalendarDataSync,
    PostgreSQLDataSync,
)
from baserow.contrib.database.data_sync.registries import (
    data_sync_type_registry,
    two_way_sync_strategy_type_registry,
)
from baserow.core.notifications.models import Notification
from baserow.test_utils.helpers import unreadable_secret
from baserow_enterprise.data_sync.handler import EnterpriseDataSyncHandler
from baserow_enterprise.data_sync.models import (
    GitHubIssuesDataSync,
    GitLabIssuesDataSync,
    HubSpotContactsDataSync,
    JiraIssuesDataSync,
)


@pytest.mark.django_db
@pytest.mark.usefixtures("enable_enterprise", "synced_roles")
@pytest.mark.parametrize(
    "model,secret",
    [
        (ICalCalendarDataSync, "ical_url"),
        (PostgreSQLDataSync, "postgresql_password"),
        (JiraIssuesDataSync, "jira_api_token"),
        (GitHubIssuesDataSync, "github_issues_api_token"),
        (GitLabIssuesDataSync, "gitlab_access_token"),
        (HubSpotContactsDataSync, "hubspot_access_token"),
    ],
)
def test_a_sync_with_an_unreadable_secret_contacts_nothing(data_fixture, model, secret):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_sync = model.objects.create(table=table, **{secret: unreadable_secret()})

    with (
        responses.RequestsMock() as requests_out,
        patch(
            "baserow.contrib.database.data_sync.postgresql_data_sync_type.psycopg"
        ) as postgresql,
    ):
        synced = DataSyncHandler().sync_data_sync_table(user, data_sync)

    assert "can't be read" in synced.last_error
    assert len(requests_out.calls) == 0
    assert postgresql.connect.call_count == 0


@pytest.mark.django_db
@pytest.mark.usefixtures("enable_enterprise", "synced_roles")
@pytest.mark.parametrize(
    "model,secret",
    [
        (PostgreSQLDataSync, "postgresql_password"),
        (HubSpotContactsDataSync, "hubspot_access_token"),
    ],
)
def test_listing_properties_with_an_unreadable_secret_contacts_nothing(
    data_fixture, model, secret
):
    table = data_fixture.create_database_table()
    data_sync = model.objects.create(table=table, **{secret: unreadable_secret()})
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)

    with (
        responses.RequestsMock(),
        patch(
            "baserow.contrib.database.data_sync.postgresql_data_sync_type.psycopg"
        ) as postgresql,
        pytest.raises(SyncError, match="can't be read"),
    ):
        data_sync_type.get_properties(data_sync)

    assert postgresql.connect.call_count == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("enable_enterprise", "synced_roles")
def test_a_periodic_sync_with_an_unreadable_secret_isnt_a_failed_run(data_fixture):
    user = data_fixture.create_user()
    data_sync = data_fixture.create_ical_data_sync(
        user=user, ical_url=unreadable_secret()
    )
    periodic = EnterpriseDataSyncHandler.update_periodic_data_sync_interval(
        user=user, data_sync=data_sync, interval="DAILY", when=time(hour=12)
    )

    assert EnterpriseDataSyncHandler.sync_periodic_data_sync(periodic.id) is True

    periodic.refresh_from_db()
    assert periodic.consecutive_failed_count == 0
    data_sync.refresh_from_db()
    assert "can't be read" in data_sync.last_error


@pytest.mark.django_db
@pytest.mark.usefixtures("enable_enterprise", "synced_roles")
def test_a_push_with_an_unreadable_secret_is_reported_but_isnt_a_failure(data_fixture):
    user = data_fixture.create_user()
    field = data_fixture.create_text_field(user=user)
    data_sync = PostgreSQLDataSync.objects.create(
        table=field.table,
        two_way_sync=True,
        postgresql_schema="public",
        postgresql_table="users",
        postgresql_password=unreadable_secret(),
    )
    data_sync.synced_properties.create(key="id", field=field, unique_primary=True)
    strategy = two_way_sync_strategy_type_registry.get("realtime_push")
    task = Mock()
    task.request.retries = settings.BASEROW_TWO_WAY_SYNC_MAX_RETRIES

    strategy.rows_deleted(task, [{"id": 1, field.db_column: "1"}], data_sync)

    [notification] = Notification.objects.all()
    assert "can't be read" in notification.data["error"]
    data_sync.refresh_from_db()
    assert data_sync.two_way_sync
    assert data_sync.two_way_sync_consecutive_failures == 0
