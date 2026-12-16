import json
from io import BytesIO

from baserow.contrib.database.file_import.data_file import (
    read_file_import_data,
    write_file_import_data,
)


def test_write_and_read_file_import_data():
    rows = [
        ["Name", "Description"],
        ["Line\nbreak", "Carriage\r\nreturn"],
        ["Separator inside", "Next\x85line"],
        ["Ünïcödé 🚀", None, 12, True],
        [],
    ]
    configuration = {"import_fields": [1, 2]}
    file = BytesIO()

    write_file_import_data(file, rows, configuration)
    file.seek(0)
    data = read_file_import_data(file)

    assert data["configuration"] == configuration
    assert len(data["data"]) == 5
    # The rows can be iterated over more than once.
    assert list(data["data"]) == rows
    assert list(data["data"]) == rows
    assert next(iter(data["data"])) == ["Name", "Description"]


def test_write_and_read_file_import_data_without_rows():
    file = BytesIO()
    write_file_import_data(file, [], None)
    file.seek(0)
    data = read_file_import_data(file)
    assert len(data["data"]) == 0
    assert list(data["data"]) == []
    assert data["configuration"] is None

    file = BytesIO()
    write_file_import_data(file, None, None)
    file.seek(0)
    assert read_file_import_data(file) == {"data": None, "configuration": None}


def test_read_file_import_data_written_as_a_single_json_document():
    file = BytesIO(
        json.dumps(
            {"data": [["a", "b"], ["c"]], "configuration": {"import_fields": [1]}}
        ).encode()
    )
    assert read_file_import_data(file) == {
        "data": [["a", "b"], ["c"]],
        "configuration": {"import_fields": [1]},
    }
