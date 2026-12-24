from unittest.mock import patch

import pytest
import responses

from baserow.contrib.database.data_sync.exceptions import SyncError
from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.models import (
    ICalCalendarDataSync,
    PostgreSQLDataSync,
)
from baserow.contrib.database.data_sync.registries import data_sync_type_registry
from baserow.test_utils.helpers import unreadable_secret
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
