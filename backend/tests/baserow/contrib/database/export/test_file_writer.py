from io import BytesIO
from unittest.mock import MagicMock

import pytest

from baserow.contrib.database.export.exceptions import ExportJobCanceledException
from baserow.contrib.database.export.file_writer import PaginatedExportJobFileWriter


def _table_with_rows(data_fixture, count):
    table = data_fixture.create_database_table()
    model = table.get_model()
    model.objects.bulk_create([model() for _ in range(count)])
    return model.objects.order_by("id")


@pytest.mark.django_db
def test_iter_rows_returns_the_count_and_flags_the_last_row(data_fixture):
    queryset = _table_with_rows(data_fixture, 3)
    job = MagicMock()
    job.is_cancelled_or_expired.return_value = False
    writer = PaginatedExportJobFileWriter(BytesIO(), job)

    row_count, rows = writer.iter_rows(queryset)
    rows = list(rows)

    assert row_count == 3
    assert [row.id for row, _ in rows] == list(queryset.values_list("id", flat=True))
    assert [is_last for _, is_last in rows] == [False, False, True]
    assert job.progress_percentage == 100


@pytest.mark.django_db
def test_iter_rows_stops_when_the_job_is_cancelled(data_fixture):
    queryset = _table_with_rows(data_fixture, 3)
    job = MagicMock()
    job.is_cancelled_or_expired.return_value = True
    writer = PaginatedExportJobFileWriter(BytesIO(), job)
    writer.EXPORT_JOB_UPDATE_FREQUENCY_SECONDS = -1

    _, rows = writer.iter_rows(queryset)

    assert next(rows) is not None
    with pytest.raises(ExportJobCanceledException):
        next(rows)


@pytest.mark.django_db
def test_iter_rows_progress_never_goes_back_when_reading_again(data_fixture):
    queryset = _table_with_rows(data_fixture, 3)
    job = MagicMock()
    job.is_cancelled_or_expired.return_value = False
    writer = PaginatedExportJobFileWriter(BytesIO(), job)
    writer.EXPORT_JOB_UPDATE_FREQUENCY_SECONDS = -1
    list(writer.iter_rows(queryset)[1])
    assert job.progress_percentage == 100

    _, rows = writer.iter_rows(queryset)
    next(rows)
    next(rows)

    assert job.progress_percentage == 100
