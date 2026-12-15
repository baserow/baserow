from typing import Any, Dict, TypeVar

from django.conf import settings

from .exceptions import ReportMaxErrorCountExceeded

RowIndex = TypeVar("RowIndex", bound=int)


class RowErrorReport:
    def __init__(
        self,
        error_limit: int = settings.BASEROW_MAX_ROW_REPORT_ERROR_COUNT,
    ):
        """
        The RowErrorReport is a helper to track rows errors and generate a report at
        the end. Only the failing rows are tracked, so that it stays small for a
        large import.

        :param error_limit: if the error limit is exceeded, an exception is raised.
        """

        self._errors = {}
        self.error_count = 0
        self.error_limit = error_limit

    def add_error(self, row_index: RowIndex, error: Dict[str, Any]):
        """
        Adds an error to the report if the error is truthy.

        :raise ReportMaxErrorCountExceeded: if the maximum error limit is exceeded.
        """

        if not error:
            return

        self.error_count += 1
        if self.error_count > self.error_limit:
            raise ReportMaxErrorCountExceeded(self.to_dict())

        self._errors[row_index] = error

    def has_error(self, row_index: RowIndex) -> bool:
        return row_index in self._errors

    def to_dict(self) -> Dict[RowIndex, Dict[str, Any]]:
        """
        Generates the report as a dict.
        """

        return dict(sorted(self._errors.items()))
