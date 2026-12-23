from django.shortcuts import reverse

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.test_utils.helpers import change_field_type_after_next_model


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "endpoint,new_type",
    [
        ("grid:list", "text"),
        ("grid:list", "multiple_select"),
        ("grid:public_rows", "text"),
        ("grid:group-by-data", "text"),
        ("grid:public-group-by-data", "text"),
        ("gallery:list", "text"),
        ("gallery:public_rows", "multiple_select"),
        ("table", "text"),
        ("table:include", "text"),
    ],
)
def test_rows_are_listed_when_a_field_type_changes_during_the_request(
    api_client, data_fixture, mocker, endpoint, new_type
):
    user, token = data_fixture.create_user_and_token()
    auth = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    table = data_fixture.create_database_table(user=user)
    status = data_fixture.create_single_select_field(table=table, primary=True)
    shipped = data_fixture.create_select_option(field=status, value="Shipped")
    RowHandler().create_rows(user, table, [{status.db_column: shipped.id}])
    if endpoint.startswith("table"):
        url = reverse("api:database:rows:list", kwargs={"table_id": table.id})
        if "include" in endpoint:
            url += f"?include={status.db_column}"
    else:
        kind = endpoint.split(":")[0]
        view = getattr(data_fixture, f"create_{kind}_view")(table=table, public=True)
        getattr(data_fixture, f"create_{kind}_view_field_options")(view, hidden=False)
        if "group-by" in endpoint:
            data_fixture.create_view_group_by(view=view, field=status)
        view_id = {"slug": view.slug} if "public" in endpoint else {"view_id": view.id}
        url = reverse(f"api:database:views:{endpoint}", kwargs=view_id)
    change_field_type_after_next_model(mocker, user, status, new_type)
    api_client.raise_request_exception = False

    response = api_client.get(url, **auth)

    assert response.status_code == 200
    assert "Shipped" in response.content.decode()
    assert response.json() == api_client.get(url, **auth).json()
