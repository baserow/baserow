from django.shortcuts import reverse
from django.test.utils import override_settings

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.test_utils.helpers import change_field_type_after_next_model


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("endpoint", ["list", "public_rows"])
@pytest.mark.parametrize(
    "kind,date", [("kanban", ""), ("calendar", "date"), ("timeline", "start_date")]
)
def test_premium_view_rows_are_listed_when_a_field_type_changes_during_the_request(
    api_client, premium_data_fixture, mocker, kind, date, endpoint
):
    fixture = premium_data_fixture
    user, token = fixture.create_user_and_token(has_active_premium_license=True)
    table = fixture.create_database_table(user=user)
    day = fixture.create_date_field(table=table, primary=True)
    status = fixture.create_single_select_field(table=table)
    shipped = fixture.create_select_option(field=status, value="Shipped")
    row = {status.db_column: shipped.id, day.db_column: "2026-12-02"}
    RowHandler().create_rows(user, table, [row])
    options = {f"{date}_field": day} if date else {}
    view = getattr(fixture, f"create_{kind}_view")(table=table, public=True, **options)
    getattr(fixture, f"create_{kind}_view_field_options")(view, hidden=False)
    view_id = {"view_id": view.id} if endpoint == "list" else {"slug": view.slug}
    url = reverse(f"api:database:views:{kind}:{endpoint}", kwargs=view_id)
    month = {"from_timestamp": "2026-12-01", "to_timestamp": "2026-12-31"}
    change_field_type_after_next_model(mocker, user, status, "text")
    api_client.raise_request_exception = False

    response = api_client.get(url, month, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == 200
    assert f'"{status.db_column}":"Shipped"' in response.content.decode()
