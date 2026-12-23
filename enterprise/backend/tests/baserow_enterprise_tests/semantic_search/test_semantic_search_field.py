from unittest.mock import patch

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_402_PAYMENT_REQUIRED,
)

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.search.tasks import periodic_check_pending_search_data
from baserow.core.services.registries import service_type_registry
from baserow.core.trash.handler import TrashHandler
from baserow_enterprise.semantic_search.handler import (
    INDEX_BATCH_ROWS,
    SemanticSearchHandler,
)
from baserow_enterprise.semantic_search.models import (
    SemanticSearchField,
    SemanticSearchPendingUpdate,
)

from .utils import enable_search_data_updates, get_chunk_counts, index

pytestmark = enable_search_data_updates


def update_field(api_client, token, field, data):
    return api_client.patch(
        reverse("api:database:fields:item", kwargs={"field_id": field.id}),
        data,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


def update_row(api_client, token, table, row, values):
    response = api_client.patch(
        reverse(
            "api:database:rows:item",
            kwargs={"table_id": table.id, "row_id": row.id},
        ),
        {f"field_{field.id}": value for field, value in values.items()},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()


def list_fields(api_client, token, table):
    return api_client.get(
        reverse("api:database:fields:list", kwargs={"table_id": table.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    ).json()


@pytest.mark.django_db
def test_enable_semantic_search_indexes_the_field(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Notes", "long_text")],
        rows=[["The quick brown fox"], ["A lazy dog"], [""]],
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = update_field(
            api_client, token, fields[0], {"semantic_search_enabled": True}
        )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["semantic_search_enabled"] is True
    assert get_chunk_counts(fields[0]) == {rows[0].id: 1, rows[1].id: 1}
    assert [
        (field["semantic_search_enabled"], field["semantic_search_status"])
        for field in list_fields(api_client, token, table)
    ] == [(True, "ready")]


@pytest.mark.django_db(transaction=True)
def test_changed_cells_are_indexed_again(api_client, data_fixture, semantic_search):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Notes", "long_text"), ("Other", "text")],
        rows=[["first", "a"], ["second", "b"]],
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})
    semantic_search.embedded_texts.clear()

    update_row(api_client, token, table, rows[0], {fields[0]: "changed"})
    update_row(api_client, token, table, rows[1], {fields[1]: "c"})
    api_client.post(
        reverse("api:database:rows:list", kwargs={"table_id": table.id}),
        {f"field_{fields[0].id}": "A " + "long text " * 300},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    # Only the changed cell and the new cell, which is split into chunks, are
    # embedded.
    assert semantic_search.embedded_texts[0] == "changed"
    assert len(semantic_search.embedded_texts) == 5
    assert sorted(get_chunk_counts(fields[0]).values()) == [1, 1, 4]
    assert not SemanticSearchPendingUpdate.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_changed_cells_dont_change_the_status(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})

    with patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast:
        update_row(api_client, token, table, rows[0], {fields[0]: "changed"})

    assert get_chunk_counts(fields[0]) == {rows[0].id: 1}
    assert "changed" in semantic_search.embedded_texts
    assert not [
        call
        for call in broadcast.delay.call_args_list
        if call.args[1]["type"] == "semantic_search_field_status_updated"
    ]
    assert SemanticSearchField.objects.get().status == "ready"


@pytest.mark.django_db
def test_status_changes_are_broadcast(
    data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(table=table)

    with patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast:
        with django_capture_on_commit_callbacks(execute=True):
            FieldHandler().update_field(user, field, semantic_search_enabled=True)

    payloads = [call.args[1] for call in broadcast.delay.call_args_list]
    # The field starts indexing, which is part of the updated field.
    assert payloads[0]["type"] == "field_updated"
    assert payloads[0]["field"]["semantic_search_status"] == "indexing"
    assert payloads[-1] == {
        "type": "semantic_search_field_status_updated",
        "field_id": field.id,
        "semantic_search_status": "ready",
    }


@pytest.mark.django_db
def test_enable_semantic_search_requires_license(
    api_client, data_fixture, enterprise_data_fixture, semantic_search
):
    enterprise_data_fixture.delete_all_licenses()
    user, token = data_fixture.create_user_and_token()
    field = data_fixture.create_text_field(user=user)

    response = update_field(api_client, token, field, {"semantic_search_enabled": True})

    assert response.status_code == HTTP_402_PAYMENT_REQUIRED
    assert not SemanticSearchField.objects.exists()


@pytest.mark.django_db
def test_enable_semantic_search_requires_embeddings_service(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)

    with override_settings(BASEROW_EMBEDDINGS_API_URL=""):
        response = api_client.post(
            reverse("api:database:fields:list", kwargs={"table_id": table.id}),
            {"name": "Text", "type": "text", "semantic_search_enabled": True},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SEMANTIC_SEARCH_NOT_AVAILABLE"


@pytest.mark.django_db
def test_enable_semantic_search_on_incompatible_field(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)

    response = api_client.post(
        reverse("api:database:fields:list", kwargs={"table_id": table.id}),
        {"name": "Number", "type": "number", "semantic_search_enabled": True},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SEMANTIC_SEARCH_NOT_SUPPORTED"


@pytest.mark.django_db(transaction=True)
def test_paused_without_license_or_service(
    api_client, data_fixture, enterprise_data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})

    with override_settings(BASEROW_EMBEDDINGS_API_URL=""):
        status = list_fields(api_client, token, table)[0]["semantic_search_status"]
    assert status == "unavailable"

    enterprise_data_fixture.delete_all_licenses()
    semantic_search.embedded_texts.clear()
    update_row(api_client, token, table, rows[0], {fields[0]: "changed"})
    update_row(api_client, token, table, rows[0], {fields[0]: "changed again"})
    # Saving the field again doesn't require the license, because semantic search
    # is already enabled.
    response = update_field(
        api_client,
        token,
        fields[0],
        {"name": "Renamed", "semantic_search_enabled": True},
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["semantic_search_status"] == "paused"
    assert semantic_search.embedded_texts == []
    # The changes made while paused are processed as one update of all rows.
    assert list(
        SemanticSearchPendingUpdate.objects.values_list("row_id", flat=True)
    ) == [None]


@pytest.mark.django_db(transaction=True)
def test_paused_fields_dont_broadcast_their_stored_status(
    api_client, data_fixture, enterprise_data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})
    enterprise_data_fixture.delete_all_licenses()

    with patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast:
        update_row(api_client, token, table, rows[0], {fields[0]: "changed"})

    # The stored status becomes `indexing`, but the field shows that it's paused.
    assert not [
        call.args[1]
        for call in broadcast.delay.call_args_list
        if call.args[1]["type"] == "semantic_search_field_status_updated"
    ]
    assert list_fields(api_client, token, table)[0]["semantic_search_status"] == (
        "paused"
    )


@pytest.mark.django_db(transaction=True)
def test_changes_arent_queued_without_vector_search(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})

    with override_settings(BASEROW_EMBEDDINGS_API_URL=""):
        update_row(api_client, token, table, rows[0], {fields[0]: "changed"})

    assert not SemanticSearchPendingUpdate.objects_and_trash.exists()


@pytest.mark.django_db(transaction=True)
def test_rows_permanently_deleted_while_paused_lose_their_vectors(
    api_client, data_fixture, enterprise_data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"], ["second"]]
    )
    update_field(api_client, token, fields[0], {"semantic_search_enabled": True})
    enterprise_data_fixture.delete_all_licenses()

    RowHandler().delete_row_by_id(user, table, rows[0].id)
    TrashHandler.empty(user, table.database.workspace_id, table.database_id)
    TrashHandler.permanently_delete_marked_trash()
    # While paused, a change queues an update of all rows instead.
    update_row(api_client, token, table, rows[1], {fields[0]: "changed"})
    periodic_check_pending_search_data()

    assert get_chunk_counts(fields[0]) == {rows[1].id: 1}


@pytest.mark.django_db
def test_index_continues_where_it_stopped(data_fixture, semantic_search):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Notes", "text")],
        rows=[[f"value {number}"] for number in range(150)],
    )
    FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)

    assert index(table, seconds=0) is False
    assert get_chunk_counts(fields[0]) == {}

    assert index(table) is True
    assert len(get_chunk_counts(fields[0])) == 150
    assert not SemanticSearchPendingUpdate.objects.exists()


@pytest.mark.django_db
def test_another_model_of_the_embeddings_service_embeds_cells_again(
    data_fixture, semantic_search
):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    with override_settings(BASEROW_EMBEDDINGS_API_URL="http://embeddings/model-a"):
        FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)
        index(table)

    with override_settings(BASEROW_EMBEDDINGS_API_URL="http://embeddings/model-b"):
        SemanticSearchHandler().queue_full_updates(
            table, [SemanticSearchField.objects.get()]
        )
        index(table)

    assert semantic_search.embedded_texts == ["first", "first"]


@pytest.mark.django_db
@override_settings(
    BASEROW_SEMANTIC_SEARCH_CHUNK_SIZE=100,
    BASEROW_SEMANTIC_SEARCH_CHUNK_OVERLAP=10,
    BASEROW_SEMANTIC_SEARCH_MAX_CHUNKS_PER_CELL=3,
)
def test_long_cells_are_limited_to_the_maximum_chunks(data_fixture, semantic_search):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Notes", "long_text")],
        rows=[["word " * 1000] for _ in range(30)],
    )
    FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)

    assert index(table) is True

    assert set(get_chunk_counts(fields[0]).values()) == {3}
    assert len(semantic_search.embedded_texts) == 90


@pytest.mark.django_db(transaction=True)
def test_index_formula_and_lookup_fields(api_client, data_fixture, semantic_search):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table, fields, rows = data_fixture.build_table(
        user=user, database=database, columns=[("Name", "text")], rows=[["hello"]]
    )
    other_table, other_fields, other_rows = data_fixture.build_table(
        user=user, database=database, columns=[("Name", "text")], rows=[["linked"]]
    )

    def create_field(data):
        return api_client.post(
            reverse("api:database:fields:list", kwargs={"table_id": table.id}),
            {"semantic_search_enabled": True, **data},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        ).json()

    link = data_fixture.create_link_row_field(
        table=table, name="Link", link_row_table=other_table
    )
    update_row(api_client, token, table, rows[0], {link: [other_rows[0].id]})
    create_field(
        {"name": "F", "type": "formula", "formula": "concat('x ', field('Name'))"}
    )
    create_field(
        {
            "name": "Lookup",
            "type": "lookup",
            "through_field_id": link.id,
            "target_field_id": other_fields[0].id,
        }
    )
    # Changing a referenced value changes the formula, so it's indexed again.
    update_row(api_client, token, table, rows[0], {fields[0]: "changed"})

    assert "x hello" in semantic_search.embedded_texts
    assert "x changed" in semantic_search.embedded_texts
    assert "linked" in semantic_search.embedded_texts


def create_text_rollup(data_fixture, user, table):
    other_table, other_fields, other_rows = data_fixture.build_table(
        user=user,
        database=table.database,
        columns=[("Name", "text")],
        rows=[["linked value"]],
    )
    link = data_fixture.create_link_row_field(
        table=table, name="Link", link_row_table=other_table
    )
    rollup = FieldHandler().create_field(
        user,
        table,
        "rollup",
        name="Rollup",
        through_field_id=link.id,
        target_field_id=other_fields[0].id,
        rollup_function="max",
    )
    return rollup, {link.db_column: [other_rows[0].id]}, "linked value"


@pytest.mark.parametrize(
    "create_field",
    [
        lambda data_fixture, premium_data_fixture, user, table: (
            data_fixture.create_email_field(table=table),
            "person@example.com",
            "person@example.com",
        ),
        lambda data_fixture, premium_data_fixture, user, table: (
            data_fixture.create_phone_number_field(table=table),
            "+31 6 12345678",
            "+31 6 12345678",
        ),
        lambda data_fixture, premium_data_fixture, user, table: (
            data_fixture.create_url_field(table=table),
            "https://baserow.io",
            "https://baserow.io",
        ),
        lambda data_fixture, premium_data_fixture, user, table: (
            data_fixture.create_long_text_field(
                table=table, long_text_enable_rich_text=True
            ),
            "**Parcel** arrived damaged",
            "**Parcel** arrived damaged",
        ),
        lambda data_fixture, premium_data_fixture, user, table: (
            premium_data_fixture.create_ai_field(table=table, ai_prompt="'summary'"),
            "Generated summary",
            "Generated summary",
        ),
        lambda data_fixture, premium_data_fixture, user, table: create_text_rollup(
            data_fixture, user, table
        ),
    ],
    ids=["email", "phone_number", "url", "rich_text", "ai", "rollup"],
)
@pytest.mark.django_db
def test_index_field_types(
    api_client, data_fixture, premium_data_fixture, semantic_search, create_field
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Name", "text")], rows=[["first"]]
    )
    field, value, expected_text = create_field(
        data_fixture, premium_data_fixture, user, table
    )
    values = value if isinstance(value, dict) else {field.db_column: value}
    RowHandler().update_row_by_id(user, table, rows[0].id, values)

    response = update_field(api_client, token, field, {"semantic_search_enabled": True})
    index(table)

    assert response.status_code == HTTP_200_OK, response.json()
    assert get_chunk_counts(field) == {rows[0].id: 1}
    assert expected_text in semantic_search.embedded_texts


@pytest.mark.django_db
def test_enable_semantic_search_on_ai_field_without_text_output(
    api_client, data_fixture, premium_data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    field = premium_data_fixture.create_ai_field(
        table=table, ai_prompt="'category'", ai_output_type="choice"
    )

    response = update_field(api_client, token, field, {"semantic_search_enabled": True})

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SEMANTIC_SEARCH_NOT_SUPPORTED"


@pytest.mark.django_db
def test_converting_to_incompatible_type_disables_semantic_search(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["1"]]
    )
    with django_capture_on_commit_callbacks(execute=True):
        update_field(api_client, token, fields[0], {"semantic_search_enabled": True})
    assert get_chunk_counts(fields[0])

    with django_capture_on_commit_callbacks(execute=True):
        response = update_field(api_client, token, fields[0], {"type": "number"})

    assert response.json()["semantic_search_enabled"] is False
    assert not SemanticSearchField.objects.exists()
    periodic_check_pending_search_data()
    assert get_chunk_counts(fields[0]) == {}


def get_semantic_search_state(api_client, token, table, field):
    listed = {item["id"]: item for item in list_fields(api_client, token, table)}
    return (
        listed[field.id]["semantic_search_enabled"],
        listed[field.id]["semantic_search_status"],
    )


@pytest.mark.django_db
def test_formula_that_stops_being_text_is_incompatible_until_it_is_again(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["1"]]
    )
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    update_field(
        api_client,
        token,
        formula,
        {"formula": "field('Notes')", "semantic_search_enabled": True},
    )
    index(table)
    assert get_chunk_counts(formula)

    # The formula isn't updated itself, but its result becomes a number.
    with django_capture_on_commit_callbacks(execute=True):
        response = update_field(api_client, token, fields[0], {"type": "number"})

    assert [
        (related["semantic_search_enabled"], related["semantic_search_status"])
        for related in response.json()["related_fields"]
    ] == [(True, "incompatible")]
    periodic_check_pending_search_data()
    assert get_chunk_counts(formula) == {}

    with django_capture_on_commit_callbacks(execute=True):
        update_field(api_client, token, fields[0], {"type": "text"})
    index(table)

    assert get_semantic_search_state(api_client, token, table, formula) == (
        True,
        "ready",
    )
    assert get_chunk_counts(formula) == {rows[0].id: 1}


@pytest.mark.django_db
def test_deleting_a_referenced_field_keeps_semantic_search_until_it_is_restored(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table, fields, rows = data_fixture.build_table(
        user=user, database=database, columns=[("Notes", "text")], rows=[["first"]]
    )
    other_table, other_fields, other_rows = data_fixture.build_table(
        user=user, database=database, columns=[("Name", "text")], rows=[["x"]]
    )
    link = data_fixture.create_link_row_field(
        table=other_table, name="Link", link_row_table=table
    )
    update_row(api_client, token, other_table, other_rows[0], {link: [rows[0].id]})
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    lookup = FieldHandler().create_field(
        user,
        other_table,
        "lookup",
        name="Lookup",
        through_field_id=link.id,
        target_field_id=fields[0].id,
    )
    for field in [formula, lookup]:
        FieldHandler().update_field(user, field, semantic_search_enabled=True)
    index(table)
    index(other_table)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.delete(
            reverse("api:database:fields:item", kwargs={"field_id": fields[0].id}),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    # Changes while it's incompatible aren't queued and don't change its status.
    update_row(api_client, token, table, rows[0], {})
    periodic_check_pending_search_data()

    assert response.status_code == HTTP_200_OK
    # The formula in the same table and the lookup in the other table.
    for field, field_table in [(formula, table), (lookup, other_table)]:
        assert get_semantic_search_state(api_client, token, field_table, field) == (
            True,
            "incompatible",
        )
        assert get_chunk_counts(field) == {}
    assert not SemanticSearchPendingUpdate.objects_and_trash.exists()

    with django_capture_on_commit_callbacks(execute=True):
        TrashHandler.restore_item(user, "field", fields[0].id)
    index(table)
    index(other_table)

    for field, field_table in [(formula, table), (lookup, other_table)]:
        assert get_semantic_search_state(api_client, token, field_table, field) == (
            True,
            "ready",
        )
    assert get_chunk_counts(formula) == {rows[0].id: 1}
    assert get_chunk_counts(lookup) == {other_rows[0].id: 1}


@pytest.mark.django_db
def test_creating_the_referenced_field_again_makes_the_formula_compatible(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="concat('note ', field('Notes'))"
    )
    FieldHandler().update_field(user, formula, semantic_search_enabled=True)
    index(table)
    with django_capture_on_commit_callbacks(execute=True):
        FieldHandler().delete_field(user, fields[0])
    assert get_semantic_search_state(api_client, token, table, formula) == (
        True,
        "incompatible",
    )

    with django_capture_on_commit_callbacks(execute=True):
        FieldHandler().create_field(user, table, "text", name="Notes")
    index(table)

    assert get_semantic_search_state(api_client, token, table, formula) == (
        True,
        "ready",
    )
    assert "note " in semantic_search.embedded_texts


@pytest.mark.django_db
def test_changing_the_formula_itself_to_a_number_disables_semantic_search(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="'text'"
    )
    update_field(
        api_client,
        token,
        formula,
        {"formula": "'text'", "semantic_search_enabled": True},
    )

    response = update_field(api_client, token, formula, {"formula": "1"})

    assert response.json()["semantic_search_enabled"] is False
    assert not SemanticSearchField.objects.exists()


@pytest.mark.django_db
def test_converting_an_incompatible_formula_to_another_type_disables_it(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    FieldHandler().update_field(user, formula, semantic_search_enabled=True)
    # The result of the formula becomes a number, so it's incompatible.
    FieldHandler().update_field(user, fields[0], new_type_name="number")

    # The field form still sends the setting of a kept field.
    response = update_field(
        api_client,
        token,
        formula,
        {"type": "button", "label": "Open", "semantic_search_enabled": True},
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["semantic_search_enabled"] is False
    assert not SemanticSearchField.objects.exists()


@pytest.mark.parametrize(
    "change",
    [
        # Converted to a type of which the compatibility doesn't depend on others.
        {"type": "text"},
        # Fixed by the user, so it's still a formula.
        {"formula": "'fixed text'"},
    ],
    ids=["converted_to_text", "formula_fixed"],
)
@pytest.mark.parametrize("send_setting", [True, False])
@pytest.mark.django_db
def test_user_making_an_incompatible_formula_compatible_indexes_it_again(
    api_client, data_fixture, semantic_search, change, send_setting
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        # A number, so the value survives converting it to a number and back.
        user=user,
        columns=[("Notes", "text")],
        rows=[["1"]],
    )
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    FieldHandler().update_field(user, formula, semantic_search_enabled=True)
    # The result of the formula becomes a number, so it's incompatible.
    FieldHandler().update_field(user, fields[0], new_type_name="number")

    # The field form sends the setting of a kept field, the API doesn't have to.
    body = {**change, "semantic_search_enabled": True} if send_setting else change
    response = update_field(api_client, token, formula, body)
    index(table)

    assert response.status_code == HTTP_200_OK, response.json()
    assert get_semantic_search_state(api_client, token, table, formula) == (
        True,
        "ready",
    )
    assert get_chunk_counts(formula) == {rows[0].id: 1}


@pytest.mark.django_db
def test_renaming_an_incompatible_formula_keeps_semantic_search(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    FieldHandler().update_field(user, formula, semantic_search_enabled=True)
    # The result of the formula becomes a number, so it's incompatible.
    FieldHandler().update_field(user, fields[0], new_type_name="number")

    response = update_field(
        api_client, token, formula, {"name": "Renamed", "formula": "field('Notes')"}
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["semantic_search_enabled"] is True
    assert response.json()["semantic_search_status"] == "incompatible"


@pytest.mark.django_db
def test_disable_semantic_search_deletes_vectors(
    api_client, data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["value"]]
    )
    with django_capture_on_commit_callbacks(execute=True):
        update_field(api_client, token, fields[0], {"semantic_search_enabled": True})

    with django_capture_on_commit_callbacks(execute=True):
        update_field(api_client, token, fields[0], {"semantic_search_enabled": False})

    assert not SemanticSearchField.objects.exists()
    # Deleted by the periodic check, like the full-text search data.
    assert get_chunk_counts(fields[0]) == {rows[0].id: 1}
    periodic_check_pending_search_data()
    assert get_chunk_counts(fields[0]) == {}
    assert not SemanticSearchPendingUpdate.objects_and_trash.exists()


@pytest.mark.django_db
def test_disabling_while_indexing_doesnt_leave_vectors(
    data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["value"]]
    )
    FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)

    def disabling_embedder(texts):
        # Someone disables semantic search while the texts are embedded.
        with django_capture_on_commit_callbacks(execute=True):
            FieldHandler().update_field(user, fields[0], semantic_search_enabled=False)
        return semantic_search(texts)

    with patch(
        "baserow_enterprise.semantic_search.handler.get_embedder",
        return_value=disabling_embedder,
    ):
        index(table)

    assert semantic_search.embedded_texts == ["value"]
    assert get_chunk_counts(fields[0]) == {}


@pytest.mark.django_db
def test_disabling_while_indexing_stops_embedding_the_other_rows(
    data_fixture, semantic_search, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Notes", "text")],
        rows=[[f"value {number}"] for number in range(INDEX_BATCH_ROWS * 3)],
    )
    FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)

    def disabling_embedder(texts):
        # Someone disables semantic search during the first request.
        if not semantic_search.embedded_texts:
            with django_capture_on_commit_callbacks(execute=True):
                FieldHandler().update_field(
                    user, fields[0], semantic_search_enabled=False
                )
        return semantic_search(texts)

    with patch(
        "baserow_enterprise.semantic_search.handler.get_embedder",
        return_value=disabling_embedder,
    ):
        index(table)

    # Only the batch that was already being embedded.
    assert len(semantic_search.embedded_texts) == INDEX_BATCH_ROWS
    assert get_chunk_counts(fields[0]) == {}


@pytest.mark.django_db
def test_field_changes_only_query_semantic_search_if_formulas_can_change(
    data_fixture, semantic_search
):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table, fields, rows = data_fixture.build_table(
        user=user,
        database=database,
        columns=[("Notes", "text"), ("Other", "text")],
        rows=[["first", "second"]],
    )
    other_table = data_fixture.create_database_table(database=database)
    formula = FieldHandler().create_field(
        user, table, "formula", name="Copy", formula="field('Notes')"
    )
    FieldHandler().update_field(user, formula, semantic_search_enabled=True)

    def count_semantic_search_queries(change) -> int:
        with CaptureQueriesContext(connection) as captured:
            change()
        # Field queries also join it to avoid a query per field, which is fine.
        return sum(
            'FROM "baserow_enterprise_semanticsearchfield"' in query["sql"]
            or query["sql"].startswith(
                'UPDATE "baserow_enterprise_semanticsearchfield"'
            )
            for query in captured.captured_queries
        )

    handler = FieldHandler()
    assert (
        count_semantic_search_queries(
            lambda: handler.update_field(user, fields[1], name="Renamed")
        )
        == 0
    )
    assert (
        count_semantic_search_queries(
            lambda: handler.create_field(user, table, "text", name="New")
        )
        == 0
    )
    assert (
        count_semantic_search_queries(
            lambda: handler.create_field(
                user, table, "link_row", name="Link", link_row_table=other_table
            )
        )
        == 0
    )
    assert (
        count_semantic_search_queries(lambda: handler.delete_field(user, fields[1]))
        == 0
    )
    # The formula breaks, so it becomes incompatible.
    assert (
        count_semantic_search_queries(lambda: handler.delete_field(user, fields[0])) > 0
    )


@pytest.mark.django_db
def test_related_fields_dont_query_semantic_search_per_field(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text"), ("Other", "text")], rows=[]
    )
    for field, dependants in [(fields[0], 1), (fields[1], 4)]:
        for number in range(dependants):
            FieldHandler().create_field(
                user,
                table,
                "formula",
                name=f"{field.name} {number}",
                formula=f"field('{field.name}')",
            )

    def count_semantic_search_queries(field) -> int:
        with CaptureQueriesContext(connection) as captured:
            response = update_field(
                api_client, token, field, {"name": f"{field.name} renamed"}
            )
        assert response.status_code == HTTP_200_OK
        assert response.json()["related_fields"]
        return sum(
            "semanticsearchfield" in query["sql"] for query in captured.captured_queries
        )

    assert count_semantic_search_queries(fields[0]) == (
        count_semantic_search_queries(fields[1])
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.field_ai
def test_changes_of_a_field_used_by_an_ai_field_reach_other_users(
    api_client, data_fixture, premium_data_fixture, subtests
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    material = data_fixture.create_text_field(table=table, name="Material")
    premium_data_fixture.register_fake_generate_ai_type()
    slogan = FieldHandler().create_field(
        user,
        table,
        "ai",
        name="Slogan",
        ai_generative_ai_type="test_generative_ai",
        ai_generative_ai_model="test_1",
        ai_prompt=f"get('fields.field_{material.id}')",
    )
    field_url = reverse("api:database:fields:item", kwargs={"field_id": material.id})
    trash_item = {"trash_item_type": "field", "trash_item_id": material.id}

    for method, url, data, message_type in [
        ("patch", field_url, {"name": "Fabric"}, "field_updated"),
        ("patch", field_url, {"type": "long_text"}, "field_updated"),
        ("delete", field_url, None, "field_deleted"),
        ("patch", reverse("api:trash:restore"), trash_item, "field_restored"),
    ]:
        with subtests.test(f"{message_type} {data}"):
            with patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast:
                response = getattr(api_client, method)(
                    url, data, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
                )

            assert response.status_code < 300, response.content
            messages = [call.args[1] for call in broadcast.delay.call_args_list]
            assert [
                [field["id"] for field in message["related_fields"]]
                for message in messages
                if message["type"] == message_type
            ] == [[slogan.id]]


@pytest.mark.django_db
def test_listing_fields_doesnt_query_per_semantic_search_field(
    api_client, data_fixture, semantic_search
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)

    def count_queries():
        with CaptureQueriesContext(connection) as captured:
            list_fields(api_client, token, table)
        return len(captured)

    field = data_fixture.create_text_field(table=table)
    FieldHandler().update_field(user, field, semantic_search_enabled=True)
    count_queries()
    one_field_queries = count_queries()

    for _ in range(4):
        field = data_fixture.create_text_field(table=table)
        FieldHandler().update_field(user, field, semantic_search_enabled=True)

    assert count_queries() == one_field_queries


@pytest.mark.django_db
def test_service_context_data_leaves_out_semantic_search(data_fixture, semantic_search):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Notes", "text")], rows=[["first"]]
    )
    FieldHandler().update_field(user, fields[0], semantic_search_enabled=True)
    aggregate = data_fixture.create_local_baserow_aggregate_rows_service(
        table=table, field=fields[0], aggregation_type="empty_count"
    )

    # The field describes the values of the aggregation, not its settings.
    field_context = (
        service_type_registry.get_by_model(aggregate)
        .get_context_data(aggregate)
        .get("field")
    )

    assert field_context["id"] == fields[0].id
    assert "semantic_search_enabled" not in field_context
    assert "semantic_search_status" not in field_context

    for number in range(3):
        data_fixture.create_single_select_field(table=table, name=f"Select {number}")
    list_rows = data_fixture.create_local_baserow_list_rows_service(table=table)

    # Only the select options of the fields are used.
    with CaptureQueriesContext(connection) as captured:
        service_type_registry.get_by_model(list_rows).get_context_data(list_rows)

    assert not [
        query
        for query in captured.captured_queries
        if 'FROM "baserow_enterprise_semanticsearchfield"' in query["sql"]
    ]
