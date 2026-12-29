"""
This file is responsible for caching Table model field attrs. These field attrs are
stored in the generated models cache in a Redis backed Django cache (or in-memory cache
for tests).

We then store cache field_attrs in the cache key:
    `full_table_model_{table_id}_{min_model_version}_{BASEROW_VERSION}`

When we construct a model we:
1. Get the table version using the table.version attribute.
2. Get that tables field_attrs from the cache.
3. Check if the version in the cache matches the latest table version in the db.
4. If they differ, re-query for all the fields and save them in the cache.
5. If they are the same use the cached field attrs.
"""

import pickle  # nosec B403
import typing
import uuid
from typing import Any, Dict, Optional

from django.conf import settings
from django.core.cache import caches
from django.core.exceptions import ImproperlyConfigured

from baserow.core.cache import local_cache
from baserow.version import VERSION as BASEROW_VERSION

if typing.TYPE_CHECKING:
    from baserow.contrib.database.table.models import Table

generated_models_cache = caches[settings.GENERATED_MODEL_CACHE_NAME]


_NOT_PREFETCHED = object()
_NOT_READ = object()


def table_model_cache_entry_key(table_id: int) -> str:
    return f"full_table_model_{table_id}_{BASEROW_VERSION}"


def table_model_local_key(table_id: int) -> str:
    """
    :param table_id: The table whose model is cached.
    :return: The request-local key of the table's model. Every other local key of
        the table starts with it, so invalidating the prefix clears them all.
    """

    return f"database_table_model_{table_id}"


def refreshed_table_version_local_key(table_id: int) -> str:
    return f"{table_model_local_key(table_id)}_refreshed"


def _prefetched_cache_entry_local_key(table_id: int) -> str:
    return f"{table_model_local_key(table_id)}_prefetched_cache_entry"


def _cache_entry_copy_local_key(table_id: int) -> str:
    return f"{table_model_local_key(table_id)}_cache_entry_copy"


def _is_cache_entry_available_locally(table_id: int) -> bool:
    prefetched = local_cache.get_if_cached(
        _prefetched_cache_entry_local_key(table_id), _NOT_PREFETCHED
    )
    return (
        prefetched is not _NOT_PREFETCHED
        or local_cache.get_if_cached(_cache_entry_copy_local_key(table_id)) is not None
    )


def prefetch_model_caches(table_ids: list[int]) -> None:
    """
    Reads the versions and cached field attrs of the tables in at most one query and
    one cache call, for the request-local cache to serve while their models are built
    one by one, for example as the related models of link row fields.

    :param table_ids: The tables whose models are about to be built.
    """

    from baserow.contrib.database.table.models import Table

    if not settings.BASEROW_USE_LOCAL_CACHE or settings.BASEROW_DISABLE_MODEL_CACHE:
        return

    table_ids = {
        table_id
        for table_id in table_ids
        if not _is_cache_entry_available_locally(table_id)
    }
    table_ids_without_version = {
        table_id
        for table_id in table_ids
        if local_cache.get_if_cached(refreshed_table_version_local_key(table_id))
        is None
    }
    if table_ids_without_version:
        versions = dict(
            Table.objects_and_trash.filter(
                id__in=table_ids_without_version
            ).values_list("id", "version")
        )
        for table_id, version in versions.items():
            local_cache.get(refreshed_table_version_local_key(table_id), version)
        # Tables that no longer exist have no entry to read.
        table_ids -= table_ids_without_version - versions.keys()
    if not table_ids:
        return

    entries = generated_models_cache.get_many(
        [table_model_cache_entry_key(table_id) for table_id in table_ids]
    )
    for table_id in table_ids:
        local_cache.get(
            _prefetched_cache_entry_local_key(table_id),
            entries.get(table_model_cache_entry_key(table_id)),
        )


def _take_prefetched_cache_entry(table_id: int) -> Any:
    """
    Returns the prefetched cache entry once, because `_get_model` mutates the field
    attrs it gets and every model needs its own copy, like a fresh cache read gives.

    :param table_id: The table whose prefetched entry is taken.
    :return: The prefetched entry, or `_NOT_PREFETCHED` if there is none.
    """

    key = _prefetched_cache_entry_local_key(table_id)
    cache_entry = local_cache.get_if_cached(key, _NOT_PREFETCHED)
    if cache_entry is not _NOT_PREFETCHED:
        local_cache.delete(key)
    return cache_entry


def _read_cache_entry(table_id: int) -> Any:
    """
    Reads the cache entry of a table, at most twice per request from the shared
    cache. A table that many others link to is needed once for each of their models,
    so the second read keeps a pickled copy that the next ones are loaded from. The
    first read doesn't, because most tables are only read once.

    :param table_id: The table whose entry is read.
    :return: An entry the caller can mutate, or None if there is none.
    """

    copy_key = _cache_entry_copy_local_key(table_id)
    # None means that the entry was read once, without keeping a copy.
    pickled_entry = local_cache.get_if_cached(copy_key, _NOT_READ)
    if pickled_entry is not _NOT_READ and pickled_entry is not None:
        return pickle.loads(pickled_entry)  # noqa: S301  # nosec B301

    cache_entry = _take_prefetched_cache_entry(table_id)
    if cache_entry is _NOT_PREFETCHED:
        cache_entry = generated_models_cache.get(table_model_cache_entry_key(table_id))

    if pickled_entry is _NOT_READ:
        local_cache.get(copy_key, None)
    elif cache_entry is not None:
        local_cache.delete(copy_key)
        local_cache.get(copy_key, pickle.dumps(cache_entry, pickle.HIGHEST_PROTOCOL))
    return cache_entry


def get_cached_model_field_attrs(
    table: "Table", version: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    :param table: The table to get the cached field attrs for.
    :param version: The table version the entry must match. Defaults to
        `table.version`, but callers that know a fresher version than the one
        carried by this particular instance should pass it explicitly.
    """

    if version is None:
        version = table.version

    cache_entry = _read_cache_entry(table.id)
    if cache_entry and cache_entry["version"] == version:
        return cache_entry["field_attrs"]
    else:
        return None


def set_cached_model_field_attrs(
    table: "Table", field_attrs: Dict[str, Any], version: Optional[str] = None
):
    """
    :param table: The table to cache the field attrs for.
    :param field_attrs: The generated field attrs to cache.
    :param version: The table version to label the entry with. Defaults to
        `table.version`. See `get_cached_model_field_attrs`.
    """

    if version is None:
        version = table.version

    cache_key = table_model_cache_entry_key(table.id)
    generated_models_cache.set(
        cache_key,
        {"field_attrs": field_attrs, "version": version},
        timeout=None,
    )
    # A copy kept by this request is of the entry that was just replaced.
    local_cache.delete(_cache_entry_copy_local_key(table.id))


def clear_generated_model_cache():
    print("Clearing Baserow's internal generated model cache...")
    if hasattr(generated_models_cache, "delete_pattern"):
        generated_models_cache.delete_pattern("full_table_model_*")
    elif settings.TESTS:
        # Just clear the entire cache in tests
        generated_models_cache.clear()
    else:
        raise ImproperlyConfigured(
            "Baserow must be run with a redis cache outside of tests."
        )
    print("Done clearing cache.")


def invalidate_table_in_model_cache(table_id: int):
    from baserow.contrib.database.table.models import Table
    from baserow.contrib.database.table.signals import table_schema_changed

    # Send signal for other potential cached values
    table_schema_changed.send(Table, table_id=table_id)

    # Delete model local cache
    local_cache.delete(f"{table_model_local_key(table_id)}*")

    if settings.BASEROW_DISABLE_MODEL_CACHE:
        return None

    new_version = str(uuid.uuid4())
    # Make sure to invalidate ourselves and any directly connected tables.

    Table.objects_and_trash.filter(id=table_id).update(version=new_version)
