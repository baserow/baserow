from typing import Any, Dict, Iterator, List, Optional

from icalendar import Calendar
from requests.exceptions import RequestException
from rest_framework import serializers

from advocate.exceptions import UnacceptableAddressException
from baserow.contrib.database.fields.models import DateField, TextField
from baserow.core.utils import ChildProgressBuilder

from .exceptions import SyncError
from .models import ICalCalendarDataSync
from .registries import DataSyncProperty, DataSyncType
from .utils import (
    DATA_SYNC_NOT_CONNECTED_ERROR,
    compare_date,
    get_data_sync_blocked_url_error,
    get_data_sync_request_function,
)

ICAL_NOT_A_CALENDAR_ERROR = (
    "Could not read the calendar file. Check that the URL points to an iCal (.ics) "
    "file."
)


class UIDICalCalendarDataSyncProperty(DataSyncProperty):
    unique_primary = True
    immutable_properties = True

    def to_baserow_field(self) -> TextField:
        return TextField(name=self.name)


class DateStartICalCalendarDataSyncProperty(DataSyncProperty):
    immutable_properties = False

    def to_baserow_field(self) -> DateField:
        return DateField(
            name=self.name,
            date_format="ISO",
            date_include_time=True,
            date_time_format="24",
            date_show_tzinfo=True,
        )

    def is_equal(self, baserow_row_value: Any, data_sync_row_value: Any) -> bool:
        return compare_date(baserow_row_value, data_sync_row_value)


class DateEndICalCalendarDataSyncProperty(DataSyncProperty):
    immutable_properties = False

    def to_baserow_field(self) -> DateField:
        return DateField(
            name=self.name,
            date_format="ISO",
            date_include_time=True,
            date_time_format="24",
            date_show_tzinfo=True,
        )

    def is_equal(self, baserow_row_value: Any, data_sync_row_value: Any) -> bool:
        return compare_date(baserow_row_value, data_sync_row_value)


class SummaryICalCalendarDataSyncProperty(DataSyncProperty):
    immutable_properties = True

    def to_baserow_field(self) -> TextField:
        return TextField(name=self.name)


class ICalCalendarDataSyncType(DataSyncType):
    type = "ical_calendar"
    model_class = ICalCalendarDataSync
    allowed_fields = ["ical_url"]
    # The secret address of a calendar gives access to it.
    sensitive_fields = ["ical_url"]
    serializer_field_names = ["ical_url"]
    request_serializer_field_names = ["ical_url"]
    serializer_field_overrides = {"ical_url": serializers.URLField(max_length=2000)}

    def get_properties(self, instance) -> List[DataSyncProperty]:
        return [
            UIDICalCalendarDataSyncProperty("uid", "Unique ID"),
            DateStartICalCalendarDataSyncProperty("dtstart", "Start date"),
            DateEndICalCalendarDataSyncProperty("dtend", "End date"),
            SummaryICalCalendarDataSyncProperty("summary", "Summary"),
        ]

    def get_all_rows(
        self,
        instance,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> Iterator[Dict]:
        # The progress bar is difficult to setup because there are only three steps
        # that must completed. We're therefore using working with a total of three
        # because it gives some sense of what's going on.
        progress = ChildProgressBuilder.build(progress_builder, child_total=3)

        if not instance.ical_url:
            raise SyncError(DATA_SYNC_NOT_CONNECTED_ERROR)

        try:
            response = get_data_sync_request_function()(
                "GET", instance.ical_url, timeout=60
            )
        except UnacceptableAddressException:
            raise SyncError(get_data_sync_blocked_url_error())
        except (RequestException, ConnectionError):
            raise SyncError("The provided URL could not be reached.")

        if not response.ok:
            raise SyncError(
                "The request to the URL didn't respond with an OK response code."
            )
        progress.increment(by=1)  # makes the total `1`

        try:
            calendar = Calendar.from_ical(response.content)
        except ValueError:
            raise SyncError(ICAL_NOT_A_CALENDAR_ERROR) from None
        progress.increment(by=1)  # makes the total `2`

        for component in calendar.walk():
            if component.name == "VEVENT":
                yield {
                    "uid": str(component.get("uid")),
                    "dtstart": getattr(component.get("dtstart"), "dt", None),
                    "dtend": getattr(component.get("dtend"), "dt", None),
                    "summary": str(component.get("summary") or ""),
                }
        progress.increment(by=1)  # makes the total `3`
