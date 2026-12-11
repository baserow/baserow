"""
The Wait service. It never sleeps: a wait is a `PendingDispatch` that asks the
consumer owning the run to resume the service once the time has passed. The
runner side is covered in `contrib/automation/nodes/test_wait_node.py`.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

import pytest
from freezegun import freeze_time

from baserow.contrib.integrations.core.models import CoreWaitService
from baserow.contrib.integrations.core.service_types import format_max_wait
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    ServiceMisconfigured,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.core.services.types import PendingDispatch
from baserow.test_utils.pytest_conftest import FakeDispatchContext

NOW = "2026-10-30 12:00:00"
NOW_ISO = "2026-10-30T12:00:00+00:00"
UNIFORM = "baserow.contrib.integrations.core.service_types.random.uniform"


@pytest.fixture(autouse=True)
def no_wait_until_jitter(settings):
    """Resume at the exact target, so the times below can be asserted."""

    settings.AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS = 0


def dispatch(service, **context):
    return service.get_type().dispatch(service, FakeDispatchContext(**context))


@pytest.mark.django_db
def test_create_core_wait_service(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get("wait")
    values = service_type.prepare_values({"seconds": "5"}, user)
    service = ServiceHandler().create_service(service_type, **values)
    assert service.seconds["formula"] == "5"


@pytest.mark.django_db
def test_update_core_wait_service(data_fixture):
    user = data_fixture.create_user()
    service = data_fixture.create_core_wait_service(seconds="5")
    service_type = service.get_type()
    values = service_type.prepare_values({"seconds": "10"}, user)
    result = ServiceHandler().update_service(service_type, service, **values)
    assert result.service.seconds["formula"] == "10"


@pytest.mark.django_db
def test_core_wait_service_generate_schema(data_fixture):
    service = data_fixture.create_core_wait_service()
    assert service.get_type().generate_schema(service) == {
        "title": f"Wait{service.id}Schema",
        "type": "object",
        "properties": {
            "seconds": {
                "type": "integer",
                "title": "Seconds",
                "description": "The number of seconds waited.",
            },
            "resumed_at": {
                "type": "string",
                "format": "date-time",
                "title": "Resumed at",
                "description": "When the wait ended.",
            },
        },
    }


@pytest.mark.django_db
def test_core_wait_service_export_serialized_keeps_the_formula(data_fixture):
    service = data_fixture.create_core_wait_service(seconds="5")
    serialized = service.get_type().export_serialized(service)
    assert serialized["type"] == "wait"
    assert serialized["seconds"]["formula"] == "5"


# Dispatching -----------------------------------------------------------------


@pytest.mark.django_db
def test_core_wait_service_dispatch_asks_to_be_resumed_after_the_seconds(
    data_fixture,
):
    service = data_fixture.create_core_wait_service(seconds="5")

    with freeze_time(NOW):
        result = dispatch(service)
        resume_at = timezone.now() + timedelta(seconds=5)

    # Nothing is produced yet: the result comes from resume_dispatch().
    assert result.data == {}
    assert result.pending == PendingDispatch(resume_at=resume_at, state={"seconds": 5})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,seconds",
    [
        pytest.param("2.0", 2, id="whole float"),
        pytest.param("'7'", 7, id="numeric text"),
    ],
)
def test_core_wait_service_dispatch_accepts_whole_numbers(
    data_fixture, formula, seconds
):
    service = data_fixture.create_core_wait_service(seconds=formula)

    with freeze_time(NOW):
        result = dispatch(service)
        resume_at = timezone.now() + timedelta(seconds=seconds)

    assert result.pending == PendingDispatch(
        resume_at=resume_at, state={"seconds": seconds}
    )


@pytest.mark.django_db
def test_core_wait_service_dispatch_with_zero_seconds_completes_at_once(
    data_fixture,
):
    service = data_fixture.create_core_wait_service(seconds="0")

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending is None
    assert result.data == {"seconds": 0, "resumed_at": NOW_ISO}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula",
    [
        pytest.param("", id="empty"),
        pytest.param("'abc'", id="text"),
        pytest.param("1.5", id="fractional"),
        pytest.param("'1.5'", id="fractional text"),
        pytest.param("minus(0, 3)", id="negative"),
        pytest.param("true", id="boolean"),
    ],
)
def test_core_wait_service_dispatch_rejects_an_invalid_number_of_seconds(
    data_fixture, formula
):
    """
    Only a whole, non-negative number of seconds is a wait. Anything else is a
    value error, so the node's error policy applies: nothing is rounded or
    clamped on the user's behalf.
    """

    service = data_fixture.create_core_wait_service(seconds=formula)

    with pytest.raises(InvalidContextContentDispatchException) as exc_info:
        dispatch(service)

    assert str(exc_info.value).startswith('Value error for property "seconds"')


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
def test_core_wait_service_dispatch_refuses_a_wait_over_the_maximum(data_fixture):
    service = data_fixture.create_core_wait_service(seconds="11")

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        dispatch(service)

    assert (
        str(exc_info.value)
        == "The wait of 11 seconds exceeds the maximum of 10 seconds."
    )


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (1, "1 second"),
        (90, "90 seconds"),
        (60, "1 minute"),
        (90 * 60, "90 minutes"),
        (60 * 60, "1 hour"),
        (36 * 60 * 60, "36 hours"),
        (24 * 60 * 60, "1 day"),
        (14 * 24 * 60 * 60, "14 days"),
    ],
)
def test_format_max_wait(seconds, expected):
    """The maximum is stated as the form states it: in its largest whole unit."""

    assert format_max_wait(seconds) == expected


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=14 * 24 * 60 * 60)
def test_core_wait_service_dispatch_states_the_maximum_also_in_days(data_fixture):
    service = data_fixture.create_core_wait_service(seconds="1209601")

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        dispatch(service)

    assert str(exc_info.value) == (
        "The wait of 1209601 seconds exceeds the maximum of 1209600 seconds (14 days)."
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
def test_core_wait_service_dispatch_accepts_a_wait_at_the_maximum(data_fixture):
    service = data_fixture.create_core_wait_service(seconds="10")

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending.state == {"seconds": 10}


@pytest.mark.django_db
def test_core_wait_service_dispatch_never_waits_with_sample_data(data_fixture):
    """
    A simulation completes at once, and what it stores as sample data is the
    result a real wait would have produced, with nothing pending in it.
    """

    service = data_fixture.create_core_wait_service(seconds="3600")

    with freeze_time(NOW):
        result = dispatch(service, use_sample_data=True)

    assert result.pending is None
    assert result.data == {"seconds": 3600, "resumed_at": NOW_ISO}

    service.refresh_from_db()
    assert service.sample_data["data"] == {"seconds": 3600, "resumed_at": NOW_ISO}
    assert "pending" not in service.sample_data


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
def test_core_wait_service_dispatch_with_sample_data_still_applies_the_maximum(
    data_fixture,
):
    """A simulation shows the error a real run would hit, instead of hiding it."""

    service = data_fixture.create_core_wait_service(seconds="11")

    with pytest.raises(ServiceImproperlyConfiguredDispatchException):
        dispatch(service, use_sample_data=True)


@pytest.mark.django_db
def test_core_wait_service_resume_dispatch_returns_the_final_result(data_fixture):
    service = data_fixture.create_core_wait_service(seconds="5")

    with freeze_time("2026-10-30 12:00:05"):
        result = service.get_type().resume_dispatch(
            service, {"seconds": 5}, FakeDispatchContext()
        )

    assert result.pending is None
    assert result.data == {"seconds": 5, "resumed_at": "2026-10-30T12:00:05+00:00"}


# The wait until mode -------------------------------------------------------


@pytest.mark.django_db
def test_core_wait_service_defaults_to_the_duration_mode(data_fixture):
    service = data_fixture.create_core_wait_service()

    service.refresh_from_db()
    assert service.mode == "duration"
    assert service.timezone == "UTC"
    assert service.until["formula"] == ""


@pytest.mark.django_db
def test_create_core_wait_service_in_until_mode(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get("wait")
    values = service_type.prepare_values(
        {
            "mode": "until",
            "until": "'2026-12-25 09:00'",
            "timezone": "Europe/Amsterdam",
        },
        user,
    )
    service = ServiceHandler().create_service(service_type, **values)

    service.refresh_from_db()
    assert service.mode == "until"
    assert service.until["formula"] == "'2026-12-25 09:00'"
    assert service.timezone == "Europe/Amsterdam"


@pytest.mark.django_db
def test_update_core_wait_service_to_until_mode(data_fixture):
    user = data_fixture.create_user()
    service = data_fixture.create_core_wait_service(seconds="5")
    service_type = service.get_type()
    values = service_type.prepare_values(
        {
            "mode": "until",
            "until": "'2026-12-25 09:00'",
            "timezone": "Europe/Amsterdam",
        },
        user,
        service,
    )
    ServiceHandler().update_service(service_type, service, **values)

    service.refresh_from_db()
    assert service.mode == "until"
    assert service.until["formula"] == "'2026-12-25 09:00'"
    assert service.timezone == "Europe/Amsterdam"
    # The other mode's formula is kept.
    assert service.seconds["formula"] == "5"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tested_mode,sample,new_mode",
    [
        ("duration", {"seconds": 5, "resumed_at": NOW_ISO}, "until"),
        (
            "until",
            {"wait_until": "2026-10-30T13:00:00+00:00", "resumed_at": NOW_ISO},
            "duration",
        ),
    ],
)
def test_update_core_wait_service_mode_clears_sample_data(
    data_fixture, tested_mode, sample, new_mode
):
    user = data_fixture.create_user()
    service = data_fixture.create_core_wait_service(
        mode=tested_mode, seconds="5", until="'2026-10-30T13:00:00Z'"
    )
    service_type = service.get_type()

    with freeze_time(NOW):
        dispatch(service, use_sample_data=True)
    service.refresh_from_db()
    assert service.sample_data["data"] == sample

    values = service_type.prepare_values({"mode": new_mode}, user, service)
    ServiceHandler().update_service(service_type, service, **values)

    # The sample describes what the other mode returns, not what the schema
    # now offers.
    service.refresh_from_db()
    assert service.sample_data is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode,sample,values",
    [
        ("duration", {"seconds": 5, "resumed_at": NOW_ISO}, {"seconds": "10"}),
        (
            "until",
            {"wait_until": "2026-10-30T13:00:00+00:00", "resumed_at": NOW_ISO},
            {"until": "'2026-10-30 14:00'", "timezone": "Europe/Amsterdam"},
        ),
        # The same mode again is no change of mode.
        ("duration", {"seconds": 5, "resumed_at": NOW_ISO}, {"mode": "duration"}),
    ],
)
def test_update_core_wait_service_in_the_same_mode_keeps_sample_data(
    data_fixture, mode, sample, values
):
    user = data_fixture.create_user()
    service = data_fixture.create_core_wait_service(
        mode=mode, seconds="5", until="'2026-10-30T13:00:00Z'"
    )
    service_type = service.get_type()

    with freeze_time(NOW):
        dispatch(service, use_sample_data=True)

    values = service_type.prepare_values(values, user, service)
    ServiceHandler().update_service(service_type, service, **values)

    service.refresh_from_db()
    assert service.sample_data["data"] == sample


@pytest.mark.django_db
def test_core_wait_service_prepare_values_refuses_an_unknown_timezone(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get("wait")

    with pytest.raises(ServiceMisconfigured) as exc_info:
        service_type.prepare_values({"timezone": "Middle/Earth"}, user)

    assert str(exc_info.value) == "The timezone `Middle/Earth` is not a valid timezone."


@pytest.mark.django_db
def test_core_wait_service_generate_schema_in_until_mode(data_fixture):
    service = data_fixture.create_core_wait_service(mode="until")
    assert service.get_type().generate_schema(service) == {
        "title": f"Wait{service.id}Schema",
        "type": "object",
        "properties": {
            "wait_until": {
                "type": "string",
                "format": "date-time",
                "title": "Wait until",
                "description": "The date and time the node waited until.",
            },
            "resumed_at": {
                "type": "string",
                "format": "date-time",
                "title": "Resumed at",
                "description": "When the wait ended.",
            },
        },
    }


@pytest.mark.django_db
def test_core_wait_service_generate_schema_honours_allowed_fields(data_fixture):
    service = data_fixture.create_core_wait_service(mode="until")
    schema = service.get_type().generate_schema(service, allowed_fields=["wait_until"])
    assert list(schema["properties"]) == ["wait_until"]


@pytest.mark.django_db
def test_core_wait_service_export_serialized_keeps_the_mode(data_fixture):
    service = data_fixture.create_core_wait_service(
        seconds="5",
        mode="until",
        until="'2026-12-25 09:00'",
        timezone="Europe/Amsterdam",
    )
    serialized = service.get_type().export_serialized(service)
    assert serialized["seconds"]["formula"] == "5"
    assert serialized["mode"] == "until"
    assert serialized["until"]["formula"] == "'2026-12-25 09:00'"
    assert serialized["timezone"] == "Europe/Amsterdam"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,zone",
    [
        pytest.param("'2026-10-30 14:00'", "Europe/Amsterdam", id="local time"),
        pytest.param("'2026-10-30T13:00:00Z'", "Asia/Tokyo", id="with an offset"),
    ],
)
def test_core_wait_service_dispatch_until_asks_to_be_resumed_at_the_target(
    data_fixture, formula, zone
):
    """
    A value without an offset is read in the node's zone, a value with one is
    used as it is, whatever the node's zone.
    """

    service = data_fixture.create_core_wait_service(
        mode="until", until=formula, timezone=zone
    )

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.data == {}
    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 13, 0, tzinfo=UTC),
        state={"wait_until": "2026-10-30T13:00:00+00:00"},
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula",
    [
        pytest.param("'2026-10-30 14:00 '", id="after"),
        pytest.param("' 2026-10-30 14:00'", id="before"),
        pytest.param("concat(get('date'), ' ')", id="typed after a field"),
    ],
)
def test_core_wait_service_dispatch_until_ignores_surrounding_whitespace(
    data_fixture, formula
):
    service = data_fixture.create_core_wait_service(
        mode="until", until=formula, timezone="Europe/Amsterdam"
    )

    with freeze_time(NOW):
        result = dispatch(service, context={"date": "2026-10-30 14:00"})

    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 13, 0, tzinfo=UTC),
        state={"wait_until": "2026-10-30T13:00:00+00:00"},
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=24 * 60 * 60)
def test_core_wait_service_dispatch_until_a_date_waits_until_midnight(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-31'", timezone="Europe/Amsterdam"
    )

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 23, 0, tzinfo=UTC),
        state={"wait_until": "2026-10-30T23:00:00+00:00"},
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,wait_until",
    [
        pytest.param("'2026-10-30 12:00'", NOW_ISO, id="now"),
        pytest.param("'2026-10-29T08:30:00Z'", "2026-10-29T08:30:00+00:00", id="past"),
    ],
)
def test_core_wait_service_dispatch_until_now_or_past_completes_at_once(
    data_fixture, formula, wait_until
):
    service = data_fixture.create_core_wait_service(mode="until", until=formula)

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending is None
    assert result.data == {"wait_until": wait_until, "resumed_at": NOW_ISO}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,zone",
    [
        pytest.param("'0001-01-01'", "Asia/Tokyo", id="date"),
        pytest.param("'0001-01-01 00:00'", "Europe/Amsterdam", id="local time"),
        pytest.param("'0001-01-01T00:00:00+02:00'", "UTC", id="with an offset"),
    ],
)
@pytest.mark.parametrize("use_sample_data", [False, True])
def test_core_wait_service_dispatch_until_before_the_first_date_completes_at_once(
    data_fixture, formula, zone, use_sample_data
):
    """
    A value that falls before year 1 once in UTC is a past target like any
    other, given as the first moment a date can hold.
    """

    service = data_fixture.create_core_wait_service(
        mode="until", until=formula, timezone=zone
    )

    with freeze_time(NOW):
        result = dispatch(service, use_sample_data=use_sample_data)

    assert result.pending is None
    assert result.data == {
        "wait_until": "0001-01-01T00:00:00+00:00",
        "resumed_at": NOW_ISO,
    }


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
@pytest.mark.parametrize(
    "formula,zone",
    [
        pytest.param("'9999-12-31 23:59'", "America/Los_Angeles", id="local time"),
        pytest.param("'9999-12-31T23:59:00-08:00'", "UTC", id="with an offset"),
    ],
)
@pytest.mark.parametrize("use_sample_data", [False, True])
def test_core_wait_service_dispatch_until_after_the_last_date_is_over_the_maximum(
    data_fixture, formula, zone, use_sample_data
):
    """
    A value that falls after year 9999 once in UTC is refused like any other
    target over the maximum, named as the last moment a date can hold.
    """

    service = data_fixture.create_core_wait_service(
        mode="until", until=formula, timezone=zone
    )

    with (
        freeze_time(NOW),
        pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info,
    ):
        dispatch(service, use_sample_data=use_sample_data)

    assert str(exc_info.value) == (
        "The wait until 9999-12-31T23:59:59.999999+00:00 exceeds the maximum of "
        "10 seconds."
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,error",
    [
        pytest.param("", "The value is required", id="empty"),
        pytest.param("null()", "The value is required", id="null"),
        pytest.param("' '", "The value is required", id="whitespace"),
        pytest.param(
            "'tomorrow'", "Value cannot be converted to a datetime.", id="text"
        ),
        pytest.param("'09:00'", "Value cannot be converted to a datetime.", id="time"),
        pytest.param(
            "1765098000", "Value cannot be converted to a datetime.", id="number"
        ),
        pytest.param("true", "Value cannot be converted to a datetime.", id="boolean"),
    ],
)
def test_core_wait_service_dispatch_until_rejects_an_invalid_date(
    data_fixture, formula, error
):
    """
    An empty value is never read as "now", and nothing is guessed: a number
    is not a timestamp.
    """

    service = data_fixture.create_core_wait_service(mode="until", until=formula)

    with pytest.raises(InvalidContextContentDispatchException) as exc_info:
        dispatch(service)

    assert str(exc_info.value) == f'Value error for property "until": {error}'


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rows",
    [
        pytest.param([{"date": "2026-10-31T09:00:00Z"}], id="one item"),
        pytest.param(
            [{"date": "2026-10-31T09:00:00Z"}, {"date": "2026-11-01T09:00:00Z"}],
            id="two items",
        ),
    ],
)
def test_core_wait_service_dispatch_until_rejects_a_list(data_fixture, rows):
    """
    A path through all the items of a list gives a list, even of one item,
    never a single date: the error says to select one item or iterate.
    """

    service = data_fixture.create_core_wait_service(
        mode="until", until="get('rows.*.date')"
    )

    with (
        freeze_time(NOW),
        pytest.raises(InvalidContextContentDispatchException) as exc_info,
    ):
        dispatch(service, context={"rows": rows})

    assert str(exc_info.value) == (
        'Value error for property "until": The value is a list, not a single '
        "date. Select one item of the list instead of all of them, or place the "
        "Wait node inside an Iterator to wait for each item."
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=24 * 60 * 60)
def test_core_wait_service_dispatch_until_accepts_one_item_of_a_list(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="get('rows.0.date')"
    )

    with freeze_time(NOW):
        result = dispatch(
            service,
            context={
                "rows": [
                    {"date": "2026-10-31T09:00:00Z"},
                    {"date": "2026-11-01T09:00:00Z"},
                ]
            },
        )

    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 31, 9, 0, tzinfo=UTC),
        state={"wait_until": "2026-10-31T09:00:00+00:00"},
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=14 * 24 * 60 * 60)
def test_core_wait_service_dispatch_until_states_the_maximum_in_days(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-11-13T12:00:01Z'"
    )

    with (
        freeze_time(NOW),
        pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info,
    ):
        dispatch(service)

    assert str(exc_info.value) == (
        "The wait until 2026-11-13T12:00:01+00:00 exceeds the maximum of 14 days."
    )


@pytest.mark.django_db
def test_core_wait_service_dispatch_until_ignores_the_seconds_formula(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30 13:00'", seconds="'abc'"
    )

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending.state == {"wait_until": "2026-10-30T13:00:00+00:00"}


@pytest.mark.django_db
def test_core_wait_service_dispatch_duration_ignores_the_until_formula(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="duration", seconds="5", until="'abc'"
    )

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending.state == {"seconds": 5}


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
@pytest.mark.parametrize("use_sample_data", [False, True])
def test_core_wait_service_dispatch_until_refuses_a_target_over_the_maximum(
    data_fixture, use_sample_data
):
    """A simulation shows the error a real run would hit, instead of hiding it."""

    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T12:00:11Z'"
    )

    with (
        freeze_time(NOW),
        pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info,
    ):
        dispatch(service, use_sample_data=use_sample_data)

    assert str(exc_info.value) == (
        "The wait until 2026-10-30T12:00:11+00:00 exceeds the maximum of 10 seconds."
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=10)
def test_core_wait_service_dispatch_until_accepts_a_target_at_the_maximum(
    data_fixture,
):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T12:00:10Z'"
    )

    with freeze_time(NOW):
        result = dispatch(service)

    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 12, 0, 10, tzinfo=UTC),
        state={"wait_until": "2026-10-30T12:00:10+00:00"},
    )


@pytest.mark.django_db
def test_core_wait_service_dispatch_until_never_waits_with_sample_data(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T13:00:00Z'"
    )

    with freeze_time(NOW):
        result = dispatch(service, use_sample_data=True)

    expected = {"wait_until": "2026-10-30T13:00:00+00:00", "resumed_at": NOW_ISO}
    assert result.pending is None
    assert result.data == expected

    service.refresh_from_db()
    assert service.sample_data["data"] == expected
    assert "pending" not in service.sample_data


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_MAX_SECONDS=24 * 60 * 60)
@pytest.mark.parametrize(
    "now,formula,wait_until",
    [
        pytest.param(
            "2026-03-29 00:00:00",
            "'2026-03-29 02:30'",
            "2026-03-29T01:30:00+00:00",
            id="spring forward gap",
        ),
        pytest.param(
            "2026-10-25 00:00:00",
            "'2026-10-25 02:30'",
            "2026-10-25T00:30:00+00:00",
            id="fall back fold",
        ),
    ],
)
def test_core_wait_service_dispatch_until_across_daylight_saving(
    data_fixture, now, formula, wait_until
):
    """
    A local time in a spring-forward gap resolves to the instant after the
    transition, and an ambiguous fall-back time to its first occurrence.
    """

    service = data_fixture.create_core_wait_service(
        mode="until", until=formula, timezone="Europe/Amsterdam"
    )

    with freeze_time(now):
        result = dispatch(service)

    assert result.pending == PendingDispatch(
        resume_at=datetime.fromisoformat(wait_until),
        state={"wait_until": wait_until},
    )


@pytest.mark.django_db
def test_core_wait_service_resume_dispatch_until_returns_the_final_result(
    data_fixture,
):
    service = data_fixture.create_core_wait_service(mode="until")

    with freeze_time(NOW):
        result = service.get_type().resume_dispatch(
            service, {"wait_until": "2026-10-30T13:00:00+00:00"}, FakeDispatchContext()
        )

    assert result.pending is None
    assert result.data == {
        "wait_until": "2026-10-30T13:00:00+00:00",
        "resumed_at": NOW_ISO,
    }


@pytest.mark.django_db
def test_core_wait_service_resume_dispatch_follows_the_state_not_the_mode(
    data_fixture,
):
    """A run parked for seconds resumes as such, even if the mode changed since."""

    service = data_fixture.create_core_wait_service(mode="until")

    with freeze_time("2026-10-30 12:00:05"):
        result = service.get_type().resume_dispatch(
            service, {"seconds": 5}, FakeDispatchContext()
        )

    assert result.data == {"seconds": 5, "resumed_at": "2026-10-30T12:00:05+00:00"}


@pytest.mark.django_db
def test_core_wait_service_dispatch_until_with_an_unknown_stored_timezone(
    data_fixture,
):
    """An import can store a zone the server doesn't know."""

    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30 14:00'"
    )
    CoreWaitService.objects.filter(id=service.id).update(timezone="Middle/Earth")
    service.refresh_from_db()

    with (
        freeze_time(NOW),
        pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info,
    ):
        dispatch(service)

    assert str(exc_info.value) == "The timezone `Middle/Earth` is not a valid timezone."


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS=30)
def test_core_wait_service_dispatch_until_adds_a_random_delay_after_the_target(
    data_fixture,
):
    """The delay moves the resume only: the state still has the target."""

    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T13:00:00Z'"
    )

    with freeze_time(NOW), patch(UNIFORM, return_value=12.5) as uniform:
        result = dispatch(service)

    uniform.assert_called_once_with(0, 30)
    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 13, 0, tzinfo=UTC) + timedelta(seconds=12.5),
        state={"wait_until": "2026-10-30T13:00:00+00:00"},
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS=0)
def test_core_wait_service_dispatch_until_without_a_delay(data_fixture):
    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T13:00:00Z'"
    )

    with freeze_time(NOW), patch(UNIFORM) as uniform:
        result = dispatch(service)

    uniform.assert_not_called()
    assert result.pending.resume_at == datetime(2026, 10, 30, 13, 0, tzinfo=UTC)


@pytest.mark.django_db
@override_settings(
    AUTOMATION_WAIT_MAX_SECONDS=10, AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS=30
)
def test_core_wait_service_dispatch_until_compares_the_maximum_before_the_delay(
    data_fixture,
):
    """The delay never makes a valid wait fail."""

    service = data_fixture.create_core_wait_service(
        mode="until", until="'2026-10-30T12:00:10Z'"
    )

    with freeze_time(NOW), patch(UNIFORM, return_value=0.5):
        result = dispatch(service)

    assert result.pending == PendingDispatch(
        resume_at=datetime(2026, 10, 30, 12, 0, 10, 500000, tzinfo=UTC),
        state={"wait_until": "2026-10-30T12:00:10+00:00"},
    )


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS=60)
@pytest.mark.parametrize(
    "until,delay_max",
    [
        pytest.param("'2026-10-30T12:00:05Z'", 0.5, id="5 seconds"),
        pytest.param("'2026-10-30T12:01:00Z'", 6, id="1 minute"),
        pytest.param("'2026-10-30T12:10:00Z'", 60, id="10 minutes"),
        pytest.param("'2026-10-31T09:00:00Z'", 60, id="next day"),
    ],
)
def test_core_wait_service_dispatch_until_delays_at_most_a_tenth_of_the_wait(
    data_fixture, until, delay_max
):
    """
    A short wait stays close to its target: the delay is at most a tenth of
    the wait, and at most the setting.
    """

    service = data_fixture.create_core_wait_service(mode="until", until=until)

    with freeze_time(NOW), patch(UNIFORM, return_value=0) as uniform:
        dispatch(service)

    uniform.assert_called_once_with(0, pytest.approx(delay_max))


@pytest.mark.django_db
@override_settings(AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS=30)
@pytest.mark.parametrize(
    "service_kwargs,use_sample_data",
    [
        pytest.param(
            {"mode": "until", "until": "'2026-10-30T13:00:00Z'"},
            True,
            id="test run",
        ),
        pytest.param(
            {"mode": "until", "until": "'2026-10-29T08:30:00Z'"}, False, id="past"
        ),
        pytest.param({"mode": "duration", "seconds": "5"}, False, id="duration"),
    ],
)
def test_core_wait_service_dispatch_draws_no_delay_unless_it_waits_until(
    data_fixture, service_kwargs, use_sample_data
):
    service = data_fixture.create_core_wait_service(**service_kwargs)

    with freeze_time(NOW), patch(UNIFORM) as uniform:
        dispatch(service, use_sample_data=use_sample_data)

    uniform.assert_not_called()
