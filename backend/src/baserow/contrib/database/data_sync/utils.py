import ipaddress
import pickle  # nosec B403
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from itertools import batched
from typing import Callable, Iterable, Iterator, List

from django.conf import settings

import requests
from requests.adapters import HTTPAdapter

import advocate
from advocate.adapters import ValidatingHTTPAdapter
from baserow.contrib.database.fields.models import Field, SelectOption
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.fields.select_options import delete_select_options
from baserow.core.http_client import ValidatingPageSessionMixin
from baserow.core.task_limits import task_checkpoint
from baserow.core.utils import is_server_local_address

DATA_SYNC_BLOCKED_URL_ERROR = (
    "The provided URL is not allowed because it resolves to a private network "
    "address, or uses a port other than 80, 443, 8000, 8080 or 8443."
)

DATA_SYNC_SERVER_URL_ERROR = (
    "The provided URL is not allowed because it points to the Baserow server itself."
)

DATA_SYNC_NOT_CONNECTED_ERROR = "Fill in the connection settings to sync this table."

DATA_SYNC_UNREADABLE_SECRET_ERROR = (
    "A stored secret of this data sync can't be read. Enter it again in the connection "
    "settings."
)


def get_data_sync_blocked_url_error(
    private_address_error: str = DATA_SYNC_BLOCKED_URL_ERROR,
) -> str:
    if settings.BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS is True:
        return DATA_SYNC_SERVER_URL_ERROR
    return private_address_error


class SpooledRows:
    """
    The rows of a data sync source, written to a temporary file while they're
    fetched. They can then be read as often as needed, one batch at a time, so the
    memory used doesn't grow with the number of rows.
    """

    def __init__(self, rows: Iterable[dict], batch_size: int):
        """
        :param rows: The rows to write to the file. Read once, so it can be a
            generator.
        :param batch_size: How many rows are read back into memory at a time.
        """

        self.property_keys = set()
        self._count = 0
        self._file = tempfile.TemporaryFile(dir=settings.FILE_UPLOAD_TEMP_DIR)
        try:
            batches = batched(rows, batch_size)
            while True:
                task_checkpoint()
                batch = next(batches, None)
                if batch is None:
                    break
                for row in batch:
                    self.property_keys.update(row)
                pickle.dump(batch, self._file, protocol=pickle.HIGHEST_PROTOCOL)
                self._count += len(batch)
        except BaseException:
            self._file.close()
            raise

    def __enter__(self) -> "SpooledRows":
        return self

    def __exit__(self, *args):
        self._file.close()

    def __len__(self) -> int:
        return self._count

    def __iter__(self) -> Iterator[dict]:
        for batch in self.batches():
            yield from batch

    def batches(self) -> Iterator[tuple[dict, ...]]:
        """
        :return: The rows in the order they were fetched, a batch at a time.
        """

        self._file.seek(0)
        while True:
            task_checkpoint()
            try:
                # Only reads back what the constructor wrote to this file.
                yield pickle.load(self._file)  # noqa: S301  # nosec B301
            except EOFError:
                return


def is_synced_field_read_only(unique_primary: bool, two_way_sync: bool) -> bool:
    return unique_primary or not two_way_sync


class ServerLocalAddressValidator(advocate.AddrValidator):
    """
    Refuses only the addresses that reach the Baserow server itself or its host
    (loopback, link-local including cloud metadata, the server's own interface
    addresses, ...), on any port. Private network addresses are allowed.
    """

    def __init__(self):
        super().__init__(autodetect_local_addresses=False)
        self.port_whitelist = set()

    def is_ip_allowed(self, addr_ip, _local_addresses=None):
        return not is_server_local_address(ipaddress.ip_address(addr_ip))


class DataSyncHTTPAdapter(ValidatingHTTPAdapter):
    """
    Checks the address of every connection it opens, including each redirect. A
    request that goes through an outbound proxy (`HTTP(S)_PROXY`, honouring
    `NO_PROXY`) can't be checked: when the `BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS`
    setting is `True` (the default) it is sent through the proxy unchecked,
    otherwise it is refused with a `ProxyError`.
    """

    def __init__(self, allow_private: bool):
        self._allow_private = allow_private
        super().__init__(
            validator=ServerLocalAddressValidator() if allow_private else None
        )

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        if self._allow_private:
            manager = HTTPAdapter.proxy_manager_for(self, proxy, **proxy_kwargs)
            manager.pool_classes_by_scheme = (
                ValidatingPageSessionMixin.proxy_pool_classes
            )
            return manager
        raise requests.exceptions.ProxyError(
            "Data sync requests can't go through a proxy."
        )


class DataSyncSession(requests.Session):
    """
    When the `BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS` setting is `True` (the
    default, for backwards compatibility), private network addresses on any port
    are allowed, but never the server's own addresses. Otherwise advocate's default
    validator also refuses private addresses and ports other than 80, 443, 8000,
    8080 and 8443.
    """

    def __init__(self):
        super().__init__()
        allow_private = settings.BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS is True
        self.mount("http://", DataSyncHTTPAdapter(allow_private))
        self.mount("https://", DataSyncHTTPAdapter(allow_private))


class _DataSyncPageSession(ValidatingPageSessionMixin, DataSyncSession):
    pass


def get_data_sync_request_function() -> Callable:
    """
    Returns the request function that must be used for outgoing data sync HTTP
    requests. It validates every address it connects to, including each redirect,
    so that user configured URLs (e.g. a self-hosted GitLab instance) can't be used
    to reach Baserow's internal network (SSRF protection).
    """

    def request(method, url, **kwargs):
        with get_data_sync_session() as session:
            return session.request(method, url, **kwargs)

    return request


def get_data_sync_session() -> requests.Session:
    """
    Returns the HTTP session that must be used for outgoing data sync requests made
    through client libraries that accept a `requests` session (e.g. the Jira client).
    Works like `get_data_sync_request_function`, but for session based clients.
    """

    return _DataSyncPageSession()


def normalize_datetime(d):
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    else:
        d = d.astimezone(timezone.utc)

    d = d.replace(second=0, microsecond=0)
    return d


def normalize_date(d):
    if isinstance(d, datetime):
        d = d.date()
    return d


def compare_date(date1, date2):
    if isinstance(date1, datetime) and isinstance(date2, datetime):
        date1 = normalize_datetime(date1)
        date2 = normalize_datetime(date2)
    elif isinstance(date1, date) or isinstance(date2, date):
        date1 = normalize_date(date1)
        date2 = normalize_date(date2)
    return date1 == date2


@dataclass
class SourceOption:
    id: int
    value: str
    color: str
    order: int


def update_baserow_field_select_options(
    source_options: List[SourceOption],
    baserow_field: Field,
    existing_mapping: dict,
) -> dict:
    """
    Creates, updates or deletes the select options based on the provided
    `source_options`. This function is made to be used in the `get_metadata`
    method of a DataSyncType if it should contain select options.

    :param source_options: A list of the options that must be created for the
        `baserow_field`.
    :param baserow_field: The Baserow field where the select options must be created
        for.
    :param existing_mapping: A key value dict mapping the source option id with the
        created target option. Must be provided if the field already has select
        options. It's used to correctly create, update, or delete the options.
    :return: The key value dict mapping with the source option id as key and created
        target option id as value. Must be passed into this function the next time the
        options must be updated.
    """

    select_options_mapping = {}

    # Collect existing select options and prepare new field options. By storing
    # them all in a list, we can loop over them and decide if they should be
    # created, updated, or deleted.
    target_field_options = [
        SelectOption(
            value=field_option.value,
            color=field_option.color,
            order=field_option.order,
            field=baserow_field,
        )
        for field_option in source_options
    ]

    # Prepare lists to track which options need to be created, updated, or deleted.
    to_create = []
    to_update = []
    to_delete_ids = set(existing_mapping.values())

    # Loop through the new options to decide on create or update actions.
    for existing_option, new_option in zip(source_options, target_field_options):
        target_id = existing_mapping.get(str(existing_option.id))

        # If a target_id exists in the mapping, we update, otherwise, we create new.
        if target_id:
            new_option.id = target_id
            to_update.append((new_option, existing_option.id))
            to_delete_ids.discard(target_id)
        else:
            to_create.append((new_option, existing_option.id))

    if to_create:
        created_select_options = SelectOption.objects.bulk_create(
            [r[0] for r in to_create]
        )
        for created_option, existing_option_id in zip(
            created_select_options, [r[1] for r in to_create]
        ):
            select_options_mapping[str(existing_option_id)] = created_option.id

    if to_update:
        SelectOption.objects.bulk_update(
            [r[0] for r in to_update], fields=["value", "color", "order", "field"]
        )
        for updated_option, existing_option_id in to_update:
            select_options_mapping[str(existing_option_id)] = updated_option.id

    if to_delete_ids:
        field_type_registry.get_by_model(baserow_field).before_field_options_update(
            baserow_field, to_delete=list(to_delete_ids)
        )
        delete_select_options(id__in=to_delete_ids)

    return select_options_mapping
