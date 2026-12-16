from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from django.test.utils import override_settings

import pytest
import responses
from freezegun import freeze_time

from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.ical_data_sync_type import (
    ICAL_NOT_A_CALENDAR_ERROR,
)
from baserow.contrib.database.data_sync.models import DataSyncSyncedProperty
from baserow.contrib.database.data_sync.utils import (
    DATA_SYNC_BLOCKED_URL_ERROR,
    DATA_SYNC_SERVER_URL_ERROR,
    compare_date,
)

ICAL_FEED_WITH_ONE_ITEMS_WITHOUT_DTEND = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:Baserow / baserow.io
NAME:Calendar
X-WR-CALNAME:Calendar
X-WR-TIMEZONE:UTC
BEGIN:VEVENT
SUMMARY:row 1 - 01/09/2024
DTSTART;VALUE=DATE:20240901
DTSTAMP:20240913T130754Z
UID:http://localhost:3000/database/501/table/1436/5160/row/1
DESCRIPTION:row 1 - 01/09/2024
LAST-MODIFIED:20240913T130754Z
LOCATION:http://localhost:3000/database/501/table/1436/5160/row/1
END:VEVENT
END:VCALENDAR
"""


@pytest.mark.django_db
@responses.activate
def test_ical_sync_data_sync_table_without_dtend(data_fixture):
    responses.add(
        responses.GET,
        "https://baserow.io/ical.ics",
        status=200,
        body=ICAL_FEED_WITH_ONE_ITEMS_WITHOUT_DTEND,
    )

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="ical_calendar",
        synced_properties=["uid", "dtstart", "dtend", "summary"],
        ical_url="https://baserow.io/ical.ics",
    )
    with freeze_time("2021-01-01 12:00"):
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = {
        p.key: p.field
        for p in DataSyncSyncedProperty.objects.filter(data_sync=data_sync)
    }

    model = data_sync.table.get_model()
    sync_1_rows = list(model.objects.all())

    assert len(sync_1_rows) == 1
    assert (
        getattr(sync_1_rows[0], f"field_{fields['uid'].id}")
        == "http://localhost:3000/database/501/table/1436/5160/row/1"
    )
    assert getattr(sync_1_rows[0], f"field_{fields['dtstart'].id}") == datetime(
        2024, 9, 1, 0, 0, tzinfo=timezone.utc
    )
    assert getattr(sync_1_rows[0], f"field_{fields['dtend'].id}") is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "allow_private,error",
    [(True, DATA_SYNC_SERVER_URL_ERROR), (False, DATA_SYNC_BLOCKED_URL_ERROR)],
)
def test_ical_sync_server_local_address_blocked(data_fixture, allow_private, error):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="ical_calendar",
        synced_properties=["uid"],
        # Port 80 is in advocate's whitelist, so the private IP check itself is hit.
        ical_url="http://127.0.0.1:80/ical.ics",
    )
    with override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=allow_private):
        data_sync = handler.sync_data_sync_table(user=user, data_sync=data_sync)
    assert data_sync.last_error == error


@pytest.mark.django_db
@responses.activate
def test_ical_sync_not_a_calendar_hides_the_response(data_fixture):
    responses.add(
        responses.GET,
        "https://baserow.io/ical.ics",
        status=200,
        body="internal-secret-value",
    )

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="ical_calendar",
        synced_properties=["uid"],
        ical_url="https://baserow.io/ical.ics",
    )
    data_sync = handler.sync_data_sync_table(user=user, data_sync=data_sync)
    assert data_sync.last_error == ICAL_NOT_A_CALENDAR_ERROR


@pytest.mark.django_db
@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True)
@responses.activate
def test_ical_sync_private_address_allowed_when_setting_enabled(data_fixture):
    responses.add(
        responses.GET,
        "http://192.168.1.10:8081/ical.ics",
        status=200,
        body=ICAL_FEED_WITH_ONE_ITEMS_WITHOUT_DTEND,
    )

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="ical_calendar",
        synced_properties=["uid"],
        ical_url="http://192.168.1.10:8081/ical.ics",
    )
    data_sync = handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert data_sync.last_error is None
    model = data_sync.table.get_model()
    assert model.objects.count() == 1


@pytest.mark.django_db
def test_ical_sync_date_equal(data_fixture):
    amsterdam = ZoneInfo("Europe/Amsterdam")

    equal_dates = [
        datetime(2024, 9, 13, 12, 30, 1),
        datetime(2024, 9, 13, 12, 30, 59),
        datetime(2024, 9, 13, 12, 30, 30, tzinfo=timezone.utc),
        datetime(2024, 9, 13, 14, 30, 30, tzinfo=amsterdam),
        date(2024, 9, 13),
    ]

    for index, d1 in enumerate(equal_dates):
        for index2, d2 in enumerate(equal_dates):
            if index != index2:
                assert compare_date(d1, d2)


@pytest.mark.django_db
def test_ical_sync_date_not_equal(data_fixture):
    amsterdam = ZoneInfo("Europe/Amsterdam")

    not_equal_dates = [
        datetime(2024, 9, 13, 12, 30, 1),
        datetime(2024, 9, 13, 12, 29, 59),
        datetime(2024, 9, 13, 12, 31, 1, tzinfo=timezone.utc),
        datetime(2024, 9, 13, 14, 32, 1, tzinfo=amsterdam),
        date(2024, 9, 14),
    ]

    for index, d1 in enumerate(not_equal_dates):
        for index2, d2 in enumerate(not_equal_dates):
            if index != index2:
                assert not compare_date(d1, d2)


ICAL_FEED_WITHOUT_EVENTS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:Baserow / baserow.io
NAME:Calendar
X-WR-CALNAME:Calendar
X-WR-TIMEZONE:UTC
END:VCALENDAR
"""


@pytest.mark.django_db(transaction=True)
@responses.activate
def test_ical_sync_empty_source_after_populated_sync(data_fixture):
    """
    A source that lost all its rows must not fail the sync: with an empty fetch
    there are no rows to take the property keys from, and the stale rows still have
    to be deleted.
    """

    responses.add(
        responses.GET,
        "https://baserow.io/ical.ics",
        status=200,
        body=ICAL_FEED_WITH_ONE_ITEMS_WITHOUT_DTEND,
    )
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="ical_calendar",
        synced_properties=["uid", "dtstart", "dtend", "summary"],
        ical_url="https://baserow.io/ical.ics",
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    model = data_sync.table.get_model()
    assert model.objects.count() == 1

    responses.replace(
        responses.GET,
        "https://baserow.io/ical.ics",
        status=200,
        body=ICAL_FEED_WITHOUT_EVENTS,
    )
    data_sync.refresh_from_db()
    data_sync = handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert data_sync.last_error is None
    assert model.objects.count() == 0
