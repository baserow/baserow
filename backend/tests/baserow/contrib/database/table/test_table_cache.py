import pickle
from collections import Counter

from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings

import pytest
from django_redis.cache import RedisCache
from fakeredis import FakeConnection, FakeServer

from baserow.config.settings.base import CACHES, GENERATED_MODEL_CACHE_NAME
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.cache import (
    generated_models_cache,
    get_cached_model_field_attrs,
    set_cached_model_field_attrs,
)
from baserow.contrib.database.table.models import Table
from baserow.core.cache import local_cache
from baserow.core.trash.handler import TrashHandler


@pytest.mark.django_db
def test_creating_link_row_field_invalidates_its_link_row_related_cache(
    data_fixture, django_assert_num_queries
):
    user = data_fixture.create_user()
    unrelated_table = data_fixture.create_database_table(user=user)
    table_a = data_fixture.create_database_table(user=user)
    table_b = data_fixture.create_database_table(user=user, database=table_a.database)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version
    old_unrelated_table_version = unrelated_table.version

    FieldHandler().create_field(
        user, table_a, "link_row", link_row_table=table_b, name="new"
    )

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    unrelated_table.refresh_from_db()
    assert old_table_a_version != table_a.version
    assert old_table_b_version != table_b.version
    assert old_unrelated_table_version == unrelated_table.version


@pytest.mark.django_db
def test_converting_link_row_field_to_another_type_invalidates_its_related_tables_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    table_a, table_b, link_field = data_fixture.create_two_linked_tables(user=user)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version

    FieldHandler().update_field(user, link_field, new_type_name="text")

    table_a.refresh_from_db()
    assert table_a.version != old_table_a_version

    table_b.refresh_from_db()
    assert table_b.version != old_table_b_version


@pytest.mark.django_db
def test_converting_link_row_field_to_point_at_another_table_invalidates_its_related_tables_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    table_a, table_b, link_field = data_fixture.create_two_linked_tables(user=user)

    table_c = data_fixture.create_database_table(user, database=table_a.database)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    table_c.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version
    old_table_c_version = table_c.version

    FieldHandler().update_field(user, link_field, link_row_table=table_c)

    table_a.refresh_from_db()
    assert table_a.version != old_table_a_version

    table_b.refresh_from_db()
    assert table_b.version != old_table_b_version

    table_c.refresh_from_db()
    assert table_c.version != old_table_c_version


@pytest.mark.django_db
def test_converting_text_to_link_row_field_invalidates_its_related_tables_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    unrelated_table = data_fixture.create_database_table(user=user)
    table_a = data_fixture.create_database_table(user=user)
    table_b = data_fixture.create_database_table(user=user, database=table_a.database)
    table_a_text_field = data_fixture.create_text_field(table=table_a)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version
    old_unrelated_table_version = unrelated_table.version

    FieldHandler().update_field(
        user, table_a_text_field, "link_row", link_row_table=table_b, name="new"
    )

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    unrelated_table.refresh_from_db()
    assert old_table_a_version != table_a.version
    assert old_table_b_version != table_b.version
    assert old_unrelated_table_version == unrelated_table.version


@pytest.mark.django_db
@override_settings(BASEROW_DISABLE_MODEL_CACHE=True)
def test_can_disable_model_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    unrelated_table = data_fixture.create_database_table(user=user)
    table_a = data_fixture.create_database_table(user=user)
    table_b = data_fixture.create_database_table(user=user, database=table_a.database)
    table_a_text_field = data_fixture.create_text_field(table=table_a)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version
    old_unrelated_table_version = unrelated_table.version

    assert get_cached_model_field_attrs(table_a) is None
    assert get_cached_model_field_attrs(table_b) is None
    assert get_cached_model_field_attrs(unrelated_table) is None

    FieldHandler().update_field(
        user, table_a_text_field, "link_row", link_row_table=table_b, name="new"
    )

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    unrelated_table.refresh_from_db()
    assert old_table_a_version == table_a.version
    assert old_table_b_version == table_b.version
    assert old_unrelated_table_version == unrelated_table.version

    assert get_cached_model_field_attrs(table_a) is None
    assert get_cached_model_field_attrs(table_b) is None
    assert get_cached_model_field_attrs(unrelated_table) is None


@pytest.mark.django_db
def test_trashing_link_row_field_invalidates_its_related_tables_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    table_a, table_b, link_field = data_fixture.create_two_linked_tables(user=user)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version

    FieldHandler().delete_field(user, link_field)

    table_a.refresh_from_db()
    assert table_a.version != old_table_a_version

    table_b.refresh_from_db()
    assert table_b.version != old_table_b_version


@pytest.mark.django_db
def test_restoring_link_row_field_invalidates_its_related_tables_cache(
    data_fixture,
):
    user = data_fixture.create_user()
    table_a, table_b, link_field = data_fixture.create_two_linked_tables(user=user)

    FieldHandler().delete_field(user, link_field)

    table_a.refresh_from_db()
    table_b.refresh_from_db()
    old_table_a_version = table_a.version
    old_table_b_version = table_b.version

    TrashHandler().restore_item(user, "field", link_field.id)

    table_a.refresh_from_db()
    assert table_a.version != old_table_a_version

    table_b.refresh_from_db()
    assert table_b.version != old_table_b_version


@pytest.mark.django_db
def test_deleting_field_invalidates_tables_model_cache(data_fixture):
    field = data_fixture.create_text_field()
    table = field.table
    field.table.get_model()

    assert get_cached_model_field_attrs(table) is not None

    field.delete()

    table.refresh_from_db()
    assert get_cached_model_field_attrs(table) is None


@pytest.mark.django_db
def test_stale_related_table_instance_does_not_defeat_model_cache(data_fixture):
    """
    The cached field attrs of table A embed a `Table` instance for table B (via
    the link row field's `link_row_table`). When B's schema changes afterwards, A's
    cached attrs, and therefore that embedded instance, keep B's old version. The
    version is only refreshed once per table id per request, so when B was already
    refreshed through another instance, the stale one must not be trusted, or it
    overwrites B's cache entry with the old version and every request misses.
    """

    user = data_fixture.create_user()
    table_a, table_b, _ = data_fixture.create_two_linked_tables(user=user)

    with local_cache.context():
        table_a.get_model()

    # Change B's schema only, so that A's cached attrs keep an outdated B version.
    FieldHandler().create_field(user, table_b, "text", name="Extra")
    table_b.refresh_from_db()

    for _ in range(2):
        with local_cache.context():
            # B is refreshed through this instance first...
            table_b.get_model()
            # ...then built again as a related model from the instance embedded in
            # A's cached attrs, which must not overwrite B's entry with a stale
            # version.
            table_a.get_model()

    with local_cache.context():
        table_b.refresh_from_db()
        assert get_cached_model_field_attrs(table_b) is not None


@pytest.mark.django_db
def test_a_model_reads_the_caches_of_all_its_linked_tables_at_once(
    data_fixture, mocker
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    for index in range(3):
        linked_table = data_fixture.create_database_table(
            user=user, database=table.database
        )
        FieldHandler().create_field(
            user, table, "link_row", link_row_table=linked_table, name=f"Link {index}"
        )
    with local_cache.context():
        table.get_model()
    read_one = generated_models_cache.get
    read_many = mocker.patch.object(
        generated_models_cache,
        "get_many",
        side_effect=lambda keys: {key: read_one(key) for key in keys},
    )
    cache_get = mocker.spy(generated_models_cache, "get")
    cache_set = mocker.spy(generated_models_cache, "set")

    with local_cache.context(), CaptureQueriesContext(connection) as queries:
        model = table.get_model()

    version_reads = [q for q in queries if '"database_table"."version"' in q["sql"]]
    assert len(version_reads) == 2
    assert cache_get.call_count == 1
    assert read_many.call_count == 1
    cache_set.assert_not_called()
    assert len(model._field_objects) == 3


@pytest.mark.django_db
def test_every_model_in_a_request_reads_its_linked_tables_at_once(data_fixture, mocker):
    user = data_fixture.create_user()
    tables = [data_fixture.create_database_table(user=user)]
    for _ in range(3):
        table = data_fixture.create_database_table(
            user=user, database=tables[0].database
        )
        for linked_table in tables:
            FieldHandler().create_field(
                user,
                table,
                "link_row",
                link_row_table=linked_table,
                name=f"Link {linked_table.id}",
                has_related_field=True,
            )
        tables.append(table)
    with local_cache.context():
        for table in tables:
            table.get_model()
    read_one = generated_models_cache.get
    read_many = mocker.patch.object(
        generated_models_cache,
        "get_many",
        side_effect=lambda keys: {key: read_one(key) for key in keys},
    )
    cache_get = mocker.spy(generated_models_cache, "get")
    cache_set = mocker.spy(generated_models_cache, "set")

    with local_cache.context():
        for table in tables:
            table.get_model()

    # Every model links to all the other tables, but each entry is read once.
    read_keys = [call.args[0] for call in cache_get.call_args_list]
    for call in read_many.call_args_list:
        read_keys.extend(call.args[0])
    assert max(Counter(read_keys).values()) == 1
    assert (cache_get.call_count, read_many.call_count) == (1, 1)
    cache_set.assert_not_called()


@pytest.mark.django_db
def test_models_of_the_same_linked_table_do_not_share_fields(data_fixture):
    user = data_fixture.create_user()
    table_a = data_fixture.create_database_table(user=user)
    table_b = data_fixture.create_database_table(user=user, database=table_a.database)
    table_c = data_fixture.create_database_table(user=user, database=table_a.database)
    text_field = data_fixture.create_text_field(table=table_b)
    link_a = FieldHandler().create_field(
        user, table_a, "link_row", link_row_table=table_b, name="To B"
    )
    link_c = FieldHandler().create_field(
        user, table_c, "link_row", link_row_table=table_b, name="To B"
    )
    with local_cache.context():
        table_a.get_model()
        table_c.get_model()

    with local_cache.context():
        b_from_a = table_a.get_model()._meta.get_field(link_a.db_column).related_model
        b_from_c = table_c.get_model()._meta.get_field(link_c.db_column).related_model

    text_from_a = b_from_a._meta.get_field(text_field.db_column)
    text_from_c = b_from_c._meta.get_field(text_field.db_column)
    assert text_from_a is not text_from_c
    assert text_from_a.model is b_from_a


@pytest.mark.django_db
@pytest.mark.parametrize("chain", [False, True])
def test_updating_a_row_does_not_read_more_for_every_dependant_table(
    data_fixture, mocker, chain
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(table=table, primary=True)
    number_field = data_fixture.create_number_field(table=table)
    linked_tables = []
    # Every dependant table links to this one too, so its model is needed for each.
    shared_table = data_fixture.create_database_table(
        user=user, database=table.database
    )
    data_fixture.create_text_field(table=shared_table, primary=True)
    row = RowHandler().create_row(user, table, {})

    def create_dependant_table():
        dependant_table = data_fixture.create_database_table(
            user=user, database=table.database
        )
        data_fixture.create_text_field(table=dependant_table, primary=True)
        link_field, _ = [
            FieldHandler().create_field(
                user,
                dependant_table,
                "link_row",
                link_row_table=linked,
                name=name,
                has_related_field=not chain,
            )
            for linked, name in [(table, "Link"), (shared_table, "Shared")]
        ]
        if chain and linked_tables:
            FieldHandler().create_field(
                user,
                linked_tables[-1],
                "link_row",
                name="Next",
                link_row_table=dependant_table,
                has_related_field=False,
            )
        linked_tables.append(dependant_table)
        sum_field = FieldHandler().create_field(
            user,
            dependant_table,
            "formula",
            name="Sum",
            formula=f"sum(lookup('Link', '{number_field.name}'))",
        )
        dependant_row = RowHandler().create_row(
            user, dependant_table, {link_field.db_column: [row.id]}
        )
        return dependant_table, sum_field, dependant_row

    def update_row(value):
        with local_cache.context():
            RowHandler().update_rows(
                user,
                Table.objects.get(id=table.id),
                [{"id": row.id, number_field.db_column: value}],
            )

    # The in-memory cache of the tests does a batched read as many single ones.
    read_one = generated_models_cache.get
    read_many = mocker.patch.object(
        generated_models_cache,
        "get_many",
        side_effect=lambda keys: {key: read_one(key) for key in keys},
    )
    cache_get = mocker.spy(generated_models_cache, "get")

    def count_reads(value):
        update_row(value)  # Fills the model caches.
        cache_get.reset_mock()
        read_many.reset_mock()
        with CaptureQueriesContext(connection) as queries:
            update_row(value + 1)
        parent_queries = [
            query["sql"]
            for query in queries
            if 'FROM "database_database"' in query["sql"]
            or 'FROM "core_workspace"' in query["sql"]
        ]
        return cache_get.call_count, read_many.call_count, len(parent_queries)

    dependants = [create_dependant_table() for _ in range(2)]
    reads_with_two = count_reads(10)
    dependants += [create_dependant_table() for _ in range(3)]
    reads_with_five = count_reads(20)

    assert reads_with_five == reads_with_two
    for dependant_table, sum_field, dependant_row in dependants:
        with local_cache.context():
            dependant_row = dependant_table.get_model().objects.get(id=dependant_row.id)
        assert getattr(dependant_row, sum_field.db_column) == 21


@pytest.mark.django_db
def test_repeated_reads_return_separate_and_current_field_attrs(data_fixture, mocker):
    table = data_fixture.create_database_table()
    field = data_fixture.create_text_field(table=table)
    with local_cache.context():
        table.get_model()
    table.refresh_from_db()
    cache_get = mocker.spy(generated_models_cache, "get")

    with local_cache.context():
        reads = [get_cached_model_field_attrs(table) for _ in range(4)]
        assert cache_get.call_count == 1
        assert len({id(attrs[field.db_column]) for attrs in reads}) == 4

        # Changes to what a read returned are not seen by the next one.
        reads[-1].clear()
        assert field.db_column in get_cached_model_field_attrs(table)

        set_cached_model_field_attrs(table, {"replaced": True})
        assert get_cached_model_field_attrs(table) == {"replaced": True}


def test_model_cache_can_be_shared_with_versions_that_pickle_in_redis():
    # During a rolling deploy, both use the same Redis. The test settings replace the
    # Redis cache, so the serializer is taken from the settings they are based on.
    serializer = CACHES[GENERATED_MODEL_CACHE_NAME]["OPTIONS"]["SERIALIZER"]
    server = FakeServer()
    options = {
        "CONNECTION_POOL_KWARGS": {"connection_class": FakeConnection, "server": server}
    }
    old, new = [
        RedisCache("redis://localhost:6379/1", {"OPTIONS": {**options, **extra}})
        for extra in ({}, {"SERIALIZER": serializer})
    ]
    entry = {"field_attrs": {"field_1": "a"}, "version": "1"}

    old.set("old", entry)
    new.set("new", pickle.dumps(entry, pickle.HIGHEST_PROTOCOL))

    pickled_by_old = pickle.dumps(entry, pickle.DEFAULT_PROTOCOL)
    assert new.get("old") == pickled_by_old
    assert new.get_many(["old"]) == {"old": pickled_by_old}
    assert old.get("new") == entry
    assert new.get("missing") is None
