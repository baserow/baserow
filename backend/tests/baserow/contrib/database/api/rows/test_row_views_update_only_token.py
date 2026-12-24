from django.shortcuts import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.tokens.handler import TokenHandler


@pytest.fixture
def setup(data_fixture):
    user, jwt_token = data_fixture.create_user_and_token()
    table, linked_table, link = data_fixture.create_two_linked_tables(user=user)
    name = table.field_set.get(primary=True)
    note = data_fixture.create_text_field(table=table, name="Note")
    linked_name = linked_table.field_set.get(primary=True)
    linked_row = RowHandler().create_row(
        user, linked_table, {linked_name.db_column: "Linked secret"}
    )
    rows = [
        RowHandler().create_row(
            user,
            table,
            {name.db_column: f"Secret {i}", link.db_column: [linked_row.id]},
        )
        for i in range(2)
    ]
    return {
        "user": user,
        "jwt": f"JWT {jwt_token}",
        "table": table,
        "linked_table": linked_table,
        "name": name,
        "note": note,
        "link": link,
        "rows": rows,
    }


def create_token(setup, read_tables):
    table = setup["table"]
    token = TokenHandler().create_token(
        setup["user"], table.database.workspace, "Token"
    )
    TokenHandler().update_token_permissions(
        setup["user"],
        token,
        create=False,
        read=read_tables,
        update=[table],
        delete=False,
    )
    return f"Token {token.key}"


def patch_rows(api_client, setup, endpoint, values, auth, query=""):
    """
    Calls one of the endpoints that update rows and returns the response with the list
    of rows in it.
    """

    table_id = setup["table"].id
    rows = setup["rows"]
    if endpoint == "batch":
        url = reverse("api:database:rows:batch", kwargs={"table_id": table_id})
        body = {"items": [{"id": row.id, **values} for row in rows]}
    else:
        url = reverse(
            f"api:database:rows:{endpoint}",
            kwargs={"table_id": table_id, "row_id": rows[0].id},
        )
        body = values
    response = api_client.patch(
        f"{url}{query}", body, format="json", HTTP_AUTHORIZATION=auth
    )
    response_json = response.json()
    return response, response_json["items"] if endpoint == "batch" else [response_json]


@pytest.mark.django_db
@pytest.mark.api_rows
@pytest.mark.parametrize("query", ["", "?user_field_names=true"])
@pytest.mark.parametrize("endpoint", ["item", "batch", "move"])
@pytest.mark.parametrize("can_read_linked_table", [True, False])
def test_update_only_token_gets_only_row_ids_back(
    api_client, setup, can_read_linked_table, endpoint, query
):
    read_tables = [setup["linked_table"]] if can_read_linked_table else []
    auth = create_token(setup, read_tables)
    list_url = reverse("api:database:rows:list", kwargs={"table_id": setup["table"].id})
    response = api_client.get(list_url, HTTP_AUTHORIZATION=auth)
    assert response.status_code == HTTP_401_UNAUTHORIZED

    response, rows = patch_rows(api_client, setup, endpoint, {}, auth, query)

    assert response.status_code == HTTP_200_OK
    expected_rows = setup["rows"] if endpoint == "batch" else setup["rows"][:1]
    assert rows == [{"id": row.id} for row in expected_rows]


@pytest.mark.django_db
@pytest.mark.api_rows
@pytest.mark.parametrize("endpoint", ["item", "batch"])
def test_update_only_token_still_updates_rows(api_client, setup, endpoint):
    auth = create_token(setup, [])
    note = setup["note"].db_column

    response, rows = patch_rows(api_client, setup, endpoint, {note: "New"}, auth)

    assert response.status_code == HTTP_200_OK
    for row in rows:
        assert row == {"id": row["id"]}
        saved = setup["table"].get_model().objects.get(id=row["id"])
        assert getattr(saved, note) == "New"


@pytest.mark.django_db
@pytest.mark.api_rows
def test_update_only_token_still_moves_rows(api_client, setup):
    auth = create_token(setup, [])

    response, _ = patch_rows(api_client, setup, "move", {}, auth)

    assert response.status_code == HTTP_200_OK
    row_ids = setup["table"].get_model().objects.values_list("id", flat=True)
    assert list(row_ids) == [setup["rows"][1].id, setup["rows"][0].id]


@pytest.mark.django_db
@pytest.mark.api_rows
@pytest.mark.parametrize("auth_type", ["token", "jwt"])
@pytest.mark.parametrize("endpoint", ["item", "batch", "move"])
def test_update_with_read_access_returns_row_values(
    api_client, setup, endpoint, auth_type
):
    auth = setup["jwt"] if auth_type == "jwt" else create_token(setup, [setup["table"]])

    response, rows = patch_rows(api_client, setup, endpoint, {}, auth)

    assert response.status_code == HTTP_200_OK
    for i, row in enumerate(rows):
        assert row[setup["name"].db_column] == f"Secret {i}"
        assert row[setup["link"].db_column][0]["value"] == "Linked secret"
        assert "order" in row
