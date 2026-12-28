from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings

import pytest

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.table.cache import (
    generated_models_cache,
    get_cached_model_field_attrs,
)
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

    # One read for each model itself and one for all the tables it links to.
    assert cache_get.call_count == len(tables)
    assert read_many.call_count == len(tables)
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
