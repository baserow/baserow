import json
import os
import pickle  # nosec B403
import re
import tempfile
import uuid
from decimal import Decimal
from itertools import batched
from typing import IO, Any, Callable, Iterable, Iterator

from django.conf import settings
from django.core.files.base import File
from django.core.files.storage import Storage
from django.utils.encoding import force_bytes

import ijson

DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024
ROWS_TEMPORARY_FILE_BATCH_MAX_BYTES = 16 * 1024 * 1024


def chunk_iterator(file_obj: File, chunk_size: int = DEFAULT_CHUNK_SIZE):
    """
    Reads a file object in chunks of a specified size.

    :param file_obj: The file object to read from.
    :param chunk_size: The size of each chunk to read. Default is 4 MB.
    :yield: Chunks of the file as bytes.
    """

    while True:
        chunk = file_obj.read(chunk_size)
        if not chunk:
            break
        yield chunk


def file_chunk_generator(
    storage: Storage, file_path: str, chunk_size: int = DEFAULT_CHUNK_SIZE
):
    """
    Generator that opens a file, reads it in chunks, and yields those chunks as bytes.
    Ensures the file remains open during iteration and closes it afterward.

    :param storage: The storage to use.
    :param file_path: The path within storage to the file to read.
    :param chunk_size: The size of each chunk to read. Default is 4 MB.

    :yield: Chunks of the file as bytes.
    """

    with storage.open(file_path, mode="rb") as file_obj:
        for chunk in chunk_iterator(file_obj, chunk_size):
            yield chunk


def chunk_generator(data: str | bytes, chunk_size: int = DEFAULT_CHUNK_SIZE):
    """
    Generates chunks of data of a specified size.

    :param data: The data to be chunked.
    :param chunk_size: The size of each chunk. Default is 4 MB.
    :yield: Chunks of the data.
    """

    for i in range(0, len(data), chunk_size):
        yield force_bytes(data[i : i + chunk_size])


class RowsInTemporaryFile:
    """
    Rows that were added to a `RowsTemporaryFile`. They can be counted and read as
    often as needed, also while other rows of the same file are being read.
    """

    def __init__(self, file: IO[bytes], batches: list[tuple[int, int]], count: int):
        """
        :param file: The temporary file the rows are in. Kept, so that the file
            exists for as long as the rows are used.
        :param batches: The offset and size in the file of every batch of rows.
        :param count: The number of rows.
        """

        self._file = file
        self._batches = batches
        self._count = count

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[Any]:
        for batch in self.batches():
            yield from batch

    def batches(self) -> Iterator[tuple[Any, ...]]:
        """
        Yields the rows in the batches they were written in, which are limited in
        both the number of rows and their size.
        """

        for offset, size in self._batches:
            # Reads at the offset without moving the position of the file, which
            # is where the next rows are added.
            data = os.pread(self._file.fileno(), size, offset)
            # Only reads back what was written to this file.
            yield pickle.loads(data)  # noqa: S301  # nosec B301


class RowsTemporaryFile:
    """
    A temporary file to keep the rows of many tables in, instead of in memory. It's
    one file for all of them, because a file per table could exceed the number of
    files that a process may have open. The file is removed when it and the rows
    in it are no longer used.
    """

    def __init__(
        self,
        batch_size: int,
        batch_max_bytes: int = ROWS_TEMPORARY_FILE_BATCH_MAX_BYTES,
    ):
        """
        :param batch_size: How many rows are read back into memory at a time.
        :param batch_max_bytes: The size above which a batch is split in smaller
            ones, so that rows with a lot of data in them are read back a few at
            a time.
        """

        self.batch_size = batch_size
        self.batch_max_bytes = batch_max_bytes
        self._file = tempfile.TemporaryFile(dir=settings.FILE_UPLOAD_TEMP_DIR)
        self._size = 0

    def add(self, rows: Iterable[Any]) -> RowsInTemporaryFile:
        """
        Writes the rows to the file.

        :param rows: The rows to write. Read once, so it can be a generator.
        :return: The rows, to be read back from the file.
        """

        batches = []
        count = 0
        for batch in batched(rows, self.batch_size):
            for data in self._dump(batch):
                self._file.write(data)
                batches.append((self._size, len(data)))
                self._size += len(data)
            count += len(batch)
        self._file.flush()
        return RowsInTemporaryFile(self._file, batches, count)

    def _dump(self, batch: tuple[Any, ...]) -> Iterator[bytes]:
        data = pickle.dumps(batch, protocol=pickle.HIGHEST_PROTOCOL)
        if len(data) <= self.batch_max_bytes or len(batch) == 1:
            yield data
        else:
            middle = len(batch) // 2
            del data
            yield from self._dump(batch[:middle])
            yield from self._dump(batch[middle:])


def batched_rows(rows: Iterable[Any], batch_size: int) -> Iterator[tuple[Any, ...]]:
    """
    Yields the rows in batches. Rows in a temporary file come in the batches they
    were written in, because those are also limited in size.

    :param rows: The rows to read.
    :param batch_size: The number of rows in a batch of rows that are not in a
        temporary file.
    """

    if isinstance(rows, RowsInTemporaryFile):
        yield from rows.batches()
    else:
        yield from batched(rows, batch_size)


def json_chunk_generator(
    data: Any, indent: int | None = None, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> Iterator[bytes]:
    """
    Generates the JSON of the data in chunks, like `json.dumps` followed by
    `chunk_generator`, but without having the whole document in memory. Rows that
    are kept in a temporary file are written as a list, one item at a time.

    :param data: The data to serialize.
    :param indent: The indentation of everything apart from the items that are
        written one at a time.
    :param chunk_size: The approximate size of each chunk. Default is 4 MB.
    :yield: Chunks of the JSON as bytes.
    """

    # The document is first serialized with a placeholder for every iterable, and
    # the items are then written where the placeholders are, so that the fast
    # serializer can be used for everything.
    iterables = {}

    def default(value):
        # Only rows in a temporary file, because they can be read more than once.
        # The content of an export is generated twice.
        if not isinstance(value, RowsInTemporaryFile):
            raise TypeError(
                f"Object of type {type(value).__name__} is not JSON serializable"
            )
        placeholder = uuid.uuid4().hex
        iterables[placeholder] = value
        return placeholder

    document = json.dumps(data, indent=indent, default=default)

    def parts() -> Iterator[str]:
        if not iterables:
            yield document
            return
        # The split alternates between the text around and the placeholders.
        split = re.split(f'"({"|".join(iterables)})"', document)
        for index, part in enumerate(split):
            if index % 2 == 0:
                yield part
                continue
            yield "["
            for item_index, item in enumerate(iterables[part]):
                yield (", " if item_index else "") + json.dumps(item)
            yield "]"

    buffer, size = [], 0
    for part in parts():
        buffer.append(part)
        size += len(part)
        if size >= chunk_size:
            yield from chunk_generator("".join(buffer), chunk_size)
            buffer, size = [], 0
    if buffer:
        yield from chunk_generator("".join(buffer), chunk_size)


def load_json_with_large_lists(
    file: IO[bytes], large_lists: dict[str, Callable[[Iterator[Any]], Any]]
) -> Any:
    """
    Loads a JSON file like `json.load`, but without having the lists that can be
    large in memory. The items of such a list are handed to a function one at a
    time, and what it returns takes the place of the list.

    :param file: The JSON file, opened in binary mode.
    :param large_lists: The function to call for every list that can be large, by
        the path of the list. The path consists of the keys leading to the list,
        with `item` for a list on the way, for example `tables.item.rows`. The
        function receives an iterator of the items, which it must read before it
        returns.
    :return: The loaded data.
    """

    def parse() -> Iterator[tuple[str, str, Any]]:
        # Not parsed with `use_float`, because that fails on an integer that
        # doesn't fit in 64 bits. The other numbers are then a Decimal, while
        # `json.load` makes them a float.
        for prefix, event, value in ijson.parse(file):
            if event == "number" and isinstance(value, Decimal):
                value = float(value)
            yield prefix, event, value

    events = parse()

    def items(list_prefix: str) -> Iterator[Any]:
        item_prefix = f"{list_prefix}.item"
        item = None
        for prefix, event, value in events:
            if prefix == list_prefix and event == "end_array":
                return
            if item is None:
                item = ijson.ObjectBuilder()
            item.event(event, value)
            # Everything inside of an item has a longer prefix, apart from the
            # keys of an item that is an object.
            if prefix == item_prefix and event not in (
                "start_map",
                "start_array",
                "map_key",
            ):
                yield item.value
                item = None

    data = ijson.ObjectBuilder()
    for prefix, event, value in events:
        if event == "start_array" and prefix in large_lists:
            list_items = items(prefix)
            replacement = large_lists[prefix](list_items)
            # The parser has to be past the list before continuing, also when
            # the function didn't read all the items.
            for _ in list_items:
                pass
            # The builder adds the value of any event that doesn't start or end
            # an object or a list as it is.
            data.event("large_list", replacement)
        else:
            data.event(event, value)
    return data.value
