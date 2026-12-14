import json
from typing import Any, BinaryIO, Iterator

from baserow.contrib.database.rows.types import (
    FileImportConfiguration,
    FileImportDict,
)


class FileImportRows:
    """
    The rows of the data file of a file import job. They're read from the file one
    by one every time they're iterated over, so that a large import doesn't have to
    fit in memory. Only one iteration can be active at a time.
    """

    def __init__(self, file: BinaryIO, row_count: int):
        """
        :param file: The opened data file, which must stay open while the rows are
            used.
        :param row_count: The number of rows in the file.
        """

        self.file = file
        self.row_count = row_count

    def __len__(self) -> int:
        return self.row_count

    def __iter__(self) -> Iterator[list[Any]]:
        self.file.seek(0)
        # The first line holds everything except the rows.
        self.file.readline()
        for line in iter(self.file.readline, b""):
            yield json.loads(line)


def write_file_import_data(
    file: BinaryIO,
    data: list[list[Any]] | None,
    configuration: FileImportConfiguration | None,
):
    """
    Writes the data of a file import to the provided file, with one row per line,
    so that the rows can be read one by one later.

    :param file: The file opened for writing in binary mode.
    :param data: The rows to import, or None if a table is created without data.
    :param configuration: The optional import configuration.
    """

    def write_line(value):
        # A line break inside a value is escaped by JSON, so a row is always
        # exactly one line.
        file.write(json.dumps(value, ensure_ascii=False).encode("utf8") + b"\n")

    row_count = None if data is None else len(data)
    write_line({"configuration": configuration, "row_count": row_count})
    for row in data or []:
        write_line(row)


def read_file_import_data(file: BinaryIO) -> FileImportDict:
    """
    Reads the data of a file import, without loading the rows in memory.

    :param file: The data file opened in binary mode, which must stay open while
        the rows are used.
    :return: The rows and configuration of the import.
    """

    first_line = json.loads(file.readline())
    if "data" in first_line:
        # The file of a job that was created before the rows were written one per
        # line holds everything in a single line.
        return first_line

    row_count = first_line["row_count"]
    return {
        "data": None if row_count is None else FileImportRows(file, row_count),
        "configuration": first_line["configuration"],
    }
