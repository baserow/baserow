import io
import json

import pytest

from baserow.core.import_export.utils import (
    RowsTemporaryFile,
    batched_rows,
    json_chunk_generator,
    load_json_with_large_lists,
)


class ReadableOnceWithLength:
    def __init__(self, items):
        self.items = iter(items)

    def __len__(self):
        return 2

    def __iter__(self):
        return self.items


def test_json_chunk_generator_without_iterable_matches_json_dumps():
    data = {"name": "Test", "tables": [{"id": 1, "rows": [{"id": 1}]}]}

    assert b"".join(json_chunk_generator(data)) == json.dumps(data).encode()
    assert (
        b"".join(json_chunk_generator(data, indent=4))
        == json.dumps(data, indent=4).encode()
    )


@pytest.mark.parametrize("indent", [None, 4])
def test_json_chunk_generator_writes_iterables_as_lists(indent):
    first_rows = [{"id": 1, "field_1": 'A "quoted"\nvalue'}, {"id": 2, "field_1": None}]
    second_rows = [{"id": 3, "field_2": ["é", 1.5, True]}]
    data = {
        "tables": [
            {"id": 1, "rows": RowsTemporaryFile(2).add(first_rows), "name": "First"},
            {"id": 2, "rows": RowsTemporaryFile(2).add(second_rows), "name": "Second"},
            {"id": 3, "rows": RowsTemporaryFile(2).add([]), "name": "Empty"},
        ]
    }

    content = b"".join(json_chunk_generator(data, indent=indent))

    assert json.loads(content) == {
        "tables": [
            {"id": 1, "rows": first_rows, "name": "First"},
            {"id": 2, "rows": second_rows, "name": "Second"},
            {"id": 3, "rows": [], "name": "Empty"},
        ]
    }
    # Generating it again gives the same content, because the checksum of an
    # exported file is calculated from another run than the one that is written.
    assert b"".join(json_chunk_generator(data, indent=indent)) == content


def test_json_chunk_generator_splits_into_chunks():
    rows = [{"id": index, "field_1": "value"} for index in range(100)]
    data = {"rows": RowsTemporaryFile(2).add(rows)}

    chunks = list(json_chunk_generator(data, chunk_size=64))

    assert len(chunks) > 10
    assert all(len(chunk) <= 64 for chunk in chunks)
    assert json.loads(b"".join(chunks)) == {"rows": rows}


def test_json_chunk_generator_fails_on_value_that_is_not_serializable():
    with pytest.raises(TypeError):
        list(json_chunk_generator({"value": object()}))


@pytest.mark.parametrize(
    "rows",
    [
        (row for row in [{"id": 1}]),
        # Has a length, but is empty the second time the content is generated.
        ReadableOnceWithLength([{"id": 1}, {"id": 2}]),
        [{"id": 1}].__iter__(),
    ],
)
def test_json_chunk_generator_fails_on_iterable_that_can_be_read_only_once(rows):
    with pytest.raises(TypeError):
        list(json_chunk_generator({"rows": rows}))


def test_rows_temporary_file_keeps_the_rows_of_many_tables_in_one_file():
    rows_file = RowsTemporaryFile(batch_size=2)
    first = [{"id": index, "field_1": f"Row {index}"} for index in range(5)]
    second = [{"id": 10, "field_2": ["é", 1.5, None]}]

    first_rows = rows_file.add(row for row in first)
    empty_rows = rows_file.add([])
    second_rows = rows_file.add(second)

    assert [len(first_rows), len(empty_rows), len(second_rows)] == [5, 0, 1]
    assert list(first_rows) == first
    assert list(empty_rows) == []
    assert list(second_rows) == second
    # They can be read again, and while other rows of the file are being read.
    assert list(zip(first_rows, first_rows)) == list(zip(first, first))
    assert [(row, list(second_rows)) for row in first_rows] == [
        (row, second) for row in first
    ]
    assert first_rows._file is second_rows._file is rows_file._file


def test_rows_temporary_file_can_be_added_to_while_rows_are_being_read():
    rows_file = RowsTemporaryFile(batch_size=2)
    first_rows = rows_file.add([{"id": 1}, {"id": 2}, {"id": 3}])

    reading = iter(first_rows)
    assert next(reading) == {"id": 1}
    second_rows = rows_file.add([{"id": 4}, {"id": 5}, {"id": 6}])

    assert list(reading) == [{"id": 2}, {"id": 3}]
    assert list(second_rows) == [{"id": 4}, {"id": 5}, {"id": 6}]


def test_rows_temporary_file_splits_batches_that_are_too_large():
    rows_file = RowsTemporaryFile(batch_size=4, batch_max_bytes=1000)
    small = [{"id": index} for index in range(4)]
    large = [{"id": index, "field_1": str(index) * 1200} for index in range(4, 9)]

    small_rows = rows_file.add(small)
    large_rows = rows_file.add(large)

    assert list(small_rows.batches()) == [tuple(small)]
    # A single row is written even when it is larger than the maximum.
    assert list(large_rows.batches()) == [(row,) for row in large]
    assert len(large_rows) == 5
    assert list(large_rows) == large
    assert list(batched_rows(large_rows, 4)) == [(row,) for row in large]
    assert list(batched_rows(large, 4)) == [tuple(large[:4]), tuple(large[4:])]


def test_load_json_with_large_lists_without_large_list_matches_json_load():
    data = {
        "name": "Tést",
        "number": 1,
        "decimal": 1.5,
        "empty": None,
        "flag": True,
        "tables": [{"id": 1, "rows": [{"id": 1, "field_1": [[1, 2], {"a": []}]}]}],
    }

    loaded = load_json_with_large_lists(io.BytesIO(json.dumps(data).encode()), {})

    assert loaded == data
    assert isinstance(loaded["decimal"], float)


def test_load_json_with_large_lists_loads_numbers_like_json_load():
    content = (
        b'{"large": 100000000000000000000, "negative": -100000000000000000000, '
        b'"integer": 3, "decimal": 1.5, "zeros": -2.50, "exponent": 1E2, '
        b'"small": 0.1, "rows": [{"value": 100000000000000000000}, {"value": 0.25}]}'
    )
    received = []

    loaded = load_json_with_large_lists(
        io.BytesIO(content), {"rows": lambda rows: received.extend(rows)}
    )

    expected = json.loads(content)
    assert received == expected.pop("rows")
    assert loaded.pop("rows") is None
    assert loaded == expected
    assert {key: type(value) for key, value in loaded.items()} == {
        key: type(value) for key, value in expected.items()
    }
    assert [type(row["value"]) for row in received] == [int, float]


def test_load_json_with_large_lists_hands_over_the_items_one_at_a_time():
    first_rows = [
        {"id": 1, "field_1": 'A "quoted"\nvalue', "field_2": [{"id": 1}, [1.5, None]]},
        {"id": 2, "field_1": None, "field_2": []},
        {},
    ]
    data = {
        "id": 1,
        "tables": [
            {"id": 1, "rows": first_rows, "name": "First"},
            {"id": 2, "rows": [], "name": "Empty"},
            {"id": 3, "rows": [1, "text", None, [1, 2]], "name": "Not objects"},
        ],
        # Has the same key, but is somewhere else.
        "rows": [{"id": 4}],
        "integrations": [],
    }
    received = []

    def keep(items):
        items = list(items)
        received.append(items)
        return tuple(items)

    loaded = load_json_with_large_lists(
        io.BytesIO(json.dumps(data, indent=4).encode()), {"tables.item.rows": keep}
    )

    assert received == [first_rows, [], [1, "text", None, [1, 2]]]
    assert loaded == {
        "id": 1,
        "tables": [
            {"id": 1, "rows": tuple(first_rows), "name": "First"},
            {"id": 2, "rows": (), "name": "Empty"},
            {"id": 3, "rows": (1, "text", None, [1, 2]), "name": "Not objects"},
        ],
        "rows": [{"id": 4}],
        "integrations": [],
    }


def test_load_json_with_large_lists_continues_after_items_that_were_not_read():
    data = {"tables": [{"rows": [{"id": 1}, {"id": 2}], "name": "First"}], "id": 1}

    loaded = load_json_with_large_lists(
        io.BytesIO(json.dumps(data).encode()),
        {"tables.item.rows": lambda items: next(items)},
    )

    assert loaded == {"tables": [{"rows": {"id": 1}, "name": "First"}], "id": 1}
