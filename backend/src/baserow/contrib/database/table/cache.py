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

_LOCAL_KEY_PREFIX = "database_table_model_"
_BUILT_VERSION_SUFFIX = "_built_version"


def table_model_cache_entry_key(table_id: int) -> str:
    return f"full_table_model_{table_id}_{BASEROW_VERSION}"


def table_model_local_key(table_id: int) -> str:
    """
    :param table_id: The table whose model is cached.
    :return: The request-local key of the table's model. Every other local key of
        the table starts with it, so invalidating the prefix clears them all.
    """

    return f"{_LOCAL_KEY_PREFIX}{table_id}"


def refreshed_table_version_local_key(table_id: int) -> str:
    return f"{table_model_local_key(table_id)}_refreshed"


def built_table_version_local_key(table_id: int) -> str:
    """
    :param table_id: The table a model was built for.
    :return: The request-local key of the version the table had when its first model
        in the request was built, also for models that don't use the model cache.
    """

    return f"{table_model_local_key(table_id)}{_BUILT_VERSION_SUFFIX}"


def is_any_local_table_model_outdated() -> bool:
    """
    :return: Whether the fields of a table were changed after a model was built for
        it in the request, including a model with only some of the fields.
    """

    from baserow.contrib.database.table.models import Table

    local_versions = {}
    for key, version in local_cache.get_all_cached(_LOCAL_KEY_PREFIX).items():
        table_key = key.removeprefix(_LOCAL_KEY_PREFIX)
        if table_key.endswith(_BUILT_VERSION_SUFFIX):
            table_id = int(table_key.removesuffix(_BUILT_VERSION_SUFFIX))
            local_versions[table_id] = version
    if not local_versions:
        return False

    current_versions = Table.objects_and_trash.filter(
        id__in=local_versions
    ).values_list("id", "version")
    return any(
        version != local_versions[table_id] for table_id, version in current_versions
    )


def _prefetched_cache_entry_local_key(table_id: int) -> str:
    return f"{table_model_local_key(table_id)}_prefetched_cache_entry"


def prefetch_model_caches(table_ids: list[int]) -> None:
    """
    Reads the versions and cached field attrs of the tables in one query and one
    cache call, for the request-local cache to serve while their models are built
    one by one, for example as the related models of link row fields.

    :param table_ids: The tables whose models are about to be built.
    """

    from baserow.contrib.database.table.models import Table

    if not settings.BASEROW_USE_LOCAL_CACHE or settings.BASEROW_DISABLE_MODEL_CACHE:
        return

    table_ids = [
        table_id
        for table_id in set(table_ids)
        if local_cache.get_if_cached(refreshed_table_version_local_key(table_id))
        is None
    ]
    if not table_ids:
        return

    versions = dict(
        Table.objects_and_trash.filter(id__in=table_ids).values_list("id", "version")
    )
    entries = generated_models_cache.get_many(
        [table_model_cache_entry_key(table_id) for table_id in versions]
    )
    for table_id, version in versions.items():
        local_cache.get(refreshed_table_version_local_key(table_id), version)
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

    cache_entry = _take_prefetched_cache_entry(table.id)
    if cache_entry is _NOT_PREFETCHED:
        cache_entry = generated_models_cache.get(table_model_cache_entry_key(table.id))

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
