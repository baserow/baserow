from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from django.core.files.storage import default_storage
from django.db import transaction
from django.shortcuts import reverse
from django.test.utils import override_settings

import pytest
from freezegun import freeze_time
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.database.export.handler import ExportHandler
from baserow.contrib.database.fields.exceptions import FieldDoesNotExist
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.utils.row_edit import generate_row_edit_token
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.rows.models import RowHistory
from baserow.contrib.database.views.handler import ViewHandler
from baserow.core.trash.handler import TrashHandler


def _setup(data_fixture, allow_public_view_edit=True, **grid_kwargs):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    text_field = data_fixture.create_text_field(table=table, name="Name", primary=True)
    form_view = data_fixture.create_form_view(table=table, public=True)
    data_fixture.create_form_view_field_option(
        form_view, text_field, enabled=True, required=False
    )
    edit_field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="form_view_edit_row",
        name="Edit",
        form_view_id=form_view.id,
        allow_public_view_edit=allow_public_view_edit,
    )
    grid_view = data_fixture.create_grid_view(
        table=table, user=user, public=True, create_options=False, **grid_kwargs
    )
    data_fixture.create_grid_view_field_option(grid_view, text_field, hidden=False)
    data_fixture.create_grid_view_field_option(grid_view, edit_field, hidden=False)
    row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Hello"}
    )
    return user, table, text_field, form_view, edit_field, grid_view, row


def _request_link(api_client, view, field, row, **kwargs):
    return api_client.post(
        reverse("api:database:views:public_row_edit_link", kwargs={"slug": view.slug}),
        {"field_id": field.id, "row_id": row.id},
        format="json",
        **kwargs,
    )


def _edit_row_url(form_view, link):
    token = parse_qs(urlparse(link).query)["edit_token"][0]
    return reverse(
        "api:database:views:form:edit_row",
        kwargs={"slug": form_view.slug, "row_token": token},
    )


def _public_broadcasts(mock_broadcast, view):
    return [
        call.args[1]
        for call in mock_broadcast.delay.mock_calls
        if call.args and call.args[0] == f"view-{view.slug}"
    ]


@pytest.mark.django_db
def test_new_edit_row_field_does_not_allow_editing_from_public_views(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    form_view = data_fixture.create_form_view(table=table, public=True)

    field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="form_view_edit_row",
        name="Edit",
        form_view_id=form_view.id,
    )

    assert field.allow_public_view_edit is False


@pytest.mark.django_db
def test_public_view_lists_an_allowed_edit_row_field_without_its_links(
    data_fixture, api_client
):
    _, _, text_field, _, edit_field, grid_view, row = _setup(data_fixture)

    rows_response = api_client.get(
        reverse("api:database:views:grid:public_rows", kwargs={"slug": grid_view.slug})
    )
    row_response = api_client.get(
        reverse(
            "api:database:views:public_row",
            kwargs={"slug": grid_view.slug, "row_id": row.id},
        )
    )
    info_response = api_client.get(
        reverse("api:database:views:public_info", kwargs={"slug": grid_view.slug})
    )

    assert rows_response.status_code == HTTP_200_OK
    public_row = rows_response.json()["results"][0]
    assert public_row[text_field.db_column] == "Hello"
    assert edit_field.db_column not in public_row
    assert edit_field.db_column not in row_response.json()
    assert "edit_token" not in rows_response.content.decode()
    assert "edit_token" not in row_response.content.decode()
    fields = info_response.json()["fields"]
    assert [f["id"] for f in fields] == [text_field.id, edit_field.id]
    assert fields[1]["allow_public_view_edit"] is True


@pytest.mark.django_db
def test_public_view_leaves_out_an_edit_row_field_that_is_not_allowed(
    data_fixture, api_client
):
    _, _, text_field, _, edit_field, grid_view, _ = _setup(
        data_fixture, allow_public_view_edit=False
    )

    info_response = api_client.get(
        reverse("api:database:views:public_info", kwargs={"slug": grid_view.slug})
    )

    assert [f["id"] for f in info_response.json()["fields"]] == [text_field.id]


@pytest.mark.django_db
def test_visitor_edits_a_row_with_the_link_of_a_public_view(data_fixture, api_client):
    _, table, text_field, form_view, edit_field, grid_view, row = _setup(data_fixture)

    response = _request_link(api_client, grid_view, edit_field, row)

    assert response.status_code == HTTP_200_OK
    link = response.json()["url"]
    assert f"/form/{form_view.slug}/?edit_token=" in link
    # It isn't the permanent link the members of the workspace see.
    permanent_token = generate_row_edit_token(
        form_view.slug,
        edit_field.id,
        str(getattr(table.get_model().objects.get(), edit_field.db_column)),
    )
    assert permanent_token not in link

    url = _edit_row_url(form_view, link)
    get_response = api_client.get(url)
    patch_response = api_client.patch(
        url, {text_field.db_column: "Changed"}, format="json"
    )

    assert get_response.status_code == HTTP_200_OK
    assert get_response.json()[text_field.db_column] == "Hello"
    assert patch_response.status_code == HTTP_200_OK
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == "Changed"


@pytest.mark.django_db
@override_settings(BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_MAX_AGE_SECONDS=600)
def test_link_of_a_public_view_expires(data_fixture, api_client):
    _, _, text_field, form_view, edit_field, grid_view, row = _setup(data_fixture)

    with freeze_time("2026-01-01 12:00:00") as frozen:
        link = _request_link(api_client, grid_view, edit_field, row).json()["url"]
        url = _edit_row_url(form_view, link)

        frozen.tick(599)
        in_time = api_client.get(url)
        frozen.tick(2)
        too_late_get = api_client.get(url)
        too_late_patch = api_client.patch(
            url, {text_field.db_column: "Changed"}, format="json"
        )

    assert in_time.status_code == HTTP_200_OK
    assert too_late_get.status_code == HTTP_404_NOT_FOUND
    assert too_late_get.json()["error"] == "ERROR_EDIT_ROW_TOKEN_EXPIRED"
    assert too_late_patch.status_code == HTTP_404_NOT_FOUND
    assert too_late_patch.json()["error"] == "ERROR_EDIT_ROW_TOKEN_EXPIRED"
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == "Hello"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        "unshared",
        "trashed",
        "address_changed",
        "field_hidden",
        "row_filtered_out",
        "password_added",
        "password_changed",
        "password_removed",
    ],
)
def test_link_stops_when_the_public_view_no_longer_gives_it(
    data_fixture, api_client, change
):
    user, _, text_field, form_view, edit_field, grid_view, row = _setup(data_fixture)
    headers = {}
    if change in ("password_changed", "password_removed"):
        grid_view.set_password("first")
        grid_view.save()
        token = ViewHandler().encode_public_view_token(grid_view)
        headers["HTTP_BASEROW_VIEW_AUTHORIZATION"] = f"JWT {token}"
    link = _request_link(api_client, grid_view, edit_field, row, **headers).json()
    url = _edit_row_url(form_view, link["url"])
    before = api_client.get(url)

    if change == "unshared":
        ViewHandler().update_view(user, grid_view, public=False)
    elif change == "trashed":
        ViewHandler().delete_view(user, grid_view)
    elif change == "address_changed":
        ViewHandler().rotate_view_slug(user, grid_view)
    elif change == "field_hidden":
        ViewHandler().update_field_options(
            view=grid_view, field_options={edit_field.id: {"hidden": True}}, user=user
        )
    elif change == "row_filtered_out":
        data_fixture.create_view_filter(
            view=grid_view, field=text_field, type="equal", value="Something else"
        )
    else:
        grid_view.set_password("" if change == "password_removed" else "second")
        grid_view.save()

    get_response = api_client.get(url)
    patch_response = api_client.patch(
        url, {text_field.db_column: "Changed"}, format="json"
    )

    assert before.status_code == HTTP_200_OK
    for response in (get_response, patch_response):
        assert response.status_code == HTTP_404_NOT_FOUND
        assert response.json()["error"] == "ERROR_EDIT_ROW_TOKEN_EXPIRED"
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == "Hello"


@pytest.mark.django_db
def test_link_stops_for_a_member_when_the_view_is_unshared(data_fixture, api_client):
    user, _, _, form_view, edit_field, grid_view, row = _setup(data_fixture)
    headers = {"HTTP_AUTHORIZATION": f"JWT {data_fixture.generate_token(user)}"}
    link = _request_link(api_client, grid_view, edit_field, row, **headers).json()
    url = _edit_row_url(form_view, link["url"])
    before = api_client.get(url, **headers)

    ViewHandler().update_view(user, grid_view, public=False)

    after = api_client.get(url, **headers)
    new_link = _request_link(api_client, grid_view, edit_field, row, **headers)
    assert before.status_code == HTTP_200_OK
    assert after.status_code == HTTP_404_NOT_FOUND
    assert after.json()["error"] == "ERROR_EDIT_ROW_TOKEN_EXPIRED"
    assert new_link.status_code == HTTP_404_NOT_FOUND
    assert new_link.json()["error"] == "ERROR_VIEW_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_switching_the_field_off_stops_links_of_public_views_only(
    data_fixture, api_client
):
    user, table, _, form_view, edit_field, grid_view, row = _setup(data_fixture)
    link = _request_link(api_client, grid_view, edit_field, row).json()["url"]
    permanent_token = generate_row_edit_token(
        form_view.slug,
        edit_field.id,
        str(getattr(table.get_model().objects.get(), edit_field.db_column)),
    )

    FieldHandler().update_field(user, edit_field, allow_public_view_edit=False)

    assert api_client.get(_edit_row_url(form_view, link)).status_code == (
        HTTP_404_NOT_FOUND
    )
    new_link = _request_link(api_client, grid_view, edit_field, row)
    assert new_link.status_code == HTTP_404_NOT_FOUND
    assert new_link.json()["error"] == "ERROR_FIELD_DOES_NOT_EXIST"
    # The link a member copied from the table keeps working.
    permanent = api_client.get(
        reverse(
            "api:database:views:form:edit_row",
            kwargs={"slug": form_view.slug, "row_token": permanent_token},
        )
    )
    assert permanent.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_no_link_when_the_public_view_hides_the_field(data_fixture, api_client):
    _, _, _, _, edit_field, grid_view, row = _setup(data_fixture)
    grid_view.get_field_options().filter(field=edit_field).update(hidden=True)

    response = _request_link(api_client, grid_view, edit_field, row)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_FIELD_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_no_link_for_a_row_the_public_view_filters_out(data_fixture, api_client):
    user, table, text_field, _, edit_field, grid_view, row = _setup(data_fixture)
    data_fixture.create_view_filter(
        view=grid_view, field=text_field, type="equal", value="Hello"
    )
    other_row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Other"}
    )

    shown = _request_link(api_client, grid_view, edit_field, row)
    filtered_out = _request_link(api_client, grid_view, edit_field, other_row)

    assert shown.status_code == HTTP_200_OK
    assert filtered_out.status_code == HTTP_404_NOT_FOUND
    assert filtered_out.json()["error"] == "ERROR_ROW_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_no_link_when_the_form_is_not_public(data_fixture, api_client):
    _, _, _, form_view, edit_field, grid_view, row = _setup(data_fixture)
    form_view.public = False
    form_view.save()

    response = _request_link(api_client, grid_view, edit_field, row)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_FIELD_DOES_NOT_EXIST"


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["not_public", "trashed", "unset"])
def test_public_view_leaves_out_an_edit_row_field_without_a_public_form(
    data_fixture, api_client, change
):
    _, _, text_field, form_view, edit_field, grid_view, _ = _setup(data_fixture)
    if change == "not_public":
        form_view.public = False
        form_view.save()
    elif change == "trashed":
        form_view.trashed = True
        form_view.save()
    else:
        edit_field.form_view = None
        edit_field.save()

    info_response = api_client.get(
        reverse("api:database:views:public_info", kwargs={"slug": grid_view.slug})
    )

    assert [f["id"] for f in info_response.json()["fields"]] == [text_field.id]


@pytest.mark.django_db
def test_no_link_for_the_field_of_another_table(data_fixture, api_client):
    _, _, _, _, _, grid_view, row = _setup(data_fixture)
    _, _, _, _, other_edit_field, _, _ = _setup(data_fixture)

    response = _request_link(api_client, grid_view, other_edit_field, row)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_FIELD_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_no_link_when_the_view_is_not_public(data_fixture, api_client):
    _, _, _, _, edit_field, grid_view, row = _setup(data_fixture)
    grid_view.public = False
    grid_view.save()

    response = _request_link(api_client, grid_view, edit_field, row)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_VIEW_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_link_of_a_password_protected_view_needs_its_token(data_fixture, api_client):
    _, _, _, _, edit_field, grid_view, row = _setup(data_fixture)
    grid_view.set_password("secret")
    grid_view.save()
    token = ViewHandler().encode_public_view_token(grid_view)

    without_token = _request_link(api_client, grid_view, edit_field, row)
    with_token = _request_link(
        api_client,
        grid_view,
        edit_field,
        row,
        HTTP_BASEROW_VIEW_AUTHORIZATION=f"JWT {token}",
    )

    assert without_token.status_code == HTTP_401_UNAUTHORIZED
    assert with_token.status_code == HTTP_200_OK


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_edit_links_are_not_broadcast_to_a_public_view_that_lists_the_field(
    mock_broadcast, data_fixture
):
    user, table, text_field, _, edit_field, grid_view, row = _setup(data_fixture)
    mock_broadcast.reset_mock()

    RowHandler().update_row_by_id(
        user, table, row.id, {text_field.db_column: "Changed"}
    )

    (updated,) = _public_broadcasts(mock_broadcast, grid_view)
    assert updated["type"] == "rows_updated"
    assert updated["rows"][0][text_field.db_column] == "Changed"
    assert edit_field.db_column not in updated["rows"][0]
    assert edit_field.db_column not in updated["rows_before_update"][0]


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_switching_the_field_adds_and_removes_it_in_public_views(
    mock_broadcast, data_fixture
):
    user, _, _, _, edit_field, grid_view, _ = _setup(
        data_fixture, allow_public_view_edit=False
    )
    mock_broadcast.reset_mock()

    edit_field = FieldHandler().update_field(
        user, edit_field, allow_public_view_edit=True
    )
    FieldHandler().update_field(user, edit_field, allow_public_view_edit=False)

    refreshed, deleted = _public_broadcasts(mock_broadcast, grid_view)
    assert refreshed["type"] == "force_view_refresh"
    assert edit_field.id in [f["id"] for f in refreshed["fields"]]
    assert deleted["type"] == "field_deleted"
    assert deleted["field_id"] == edit_field.id


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_making_the_form_private_or_public_refreshes_the_public_views(
    mock_broadcast, data_fixture
):
    user, _, text_field, form_view, edit_field, grid_view, _ = _setup(data_fixture)
    mock_broadcast.reset_mock()

    form_view = (
        ViewHandler().update_view(user, form_view, public=False).updated_view_instance
    )
    ViewHandler().update_view(user, form_view, title="New title")
    ViewHandler().update_view(user, form_view, public=True)

    made_private, made_public = _public_broadcasts(mock_broadcast, grid_view)
    assert made_private["type"] == "force_view_refresh"
    assert [f["id"] for f in made_private["fields"]] == [text_field.id]
    assert made_public["type"] == "force_view_refresh"
    assert [f["id"] for f in made_public["fields"]] == [text_field.id, edit_field.id]


@pytest.mark.django_db(transaction=True)
@patch("baserow.ws.registries.broadcast_to_channel_group")
def test_trashing_and_restoring_the_form_refreshes_the_public_views(
    mock_broadcast, data_fixture
):
    user, _, text_field, form_view, edit_field, grid_view, _ = _setup(data_fixture)
    mock_broadcast.reset_mock()

    with transaction.atomic():
        ViewHandler().delete_view(user, form_view)
    with transaction.atomic():
        TrashHandler.restore_item(user, "view", form_view.id)

    trashed, restored = _public_broadcasts(mock_broadcast, grid_view)
    assert trashed["type"] == "force_view_refresh"
    assert [f["id"] for f in trashed["fields"]] == [text_field.id]
    assert restored["type"] == "force_view_refresh"
    assert [f["id"] for f in restored["fields"]] == [text_field.id, edit_field.id]


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_anonymous_export_of_a_public_view_never_has_the_links(data_fixture):
    _, table, _, _, _, grid_view, _ = _setup(data_fixture, allow_public_export=True)

    job = ExportHandler.create_pending_export_job(
        None,
        table,
        grid_view,
        {"exporter_type": "csv"},
        ViewHandler().encode_public_view_token(grid_view),
    )
    job = ExportHandler.run_export_job(job)
    with default_storage.open(
        ExportHandler.export_file_path(job.exported_file_name)
    ) as file:
        exported = file.read().decode("utf-8-sig")

    assert exported == "id,Name\r\n1,Hello\r\n"


def _form_with_restricted_select(data_fixture, required=False):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    text_field = data_fixture.create_text_field(table=table, name="Name", primary=True)
    select_field = data_fixture.create_single_select_field(table=table, name="Status")
    allowed = data_fixture.create_select_option(field=select_field, value="Allowed")
    not_allowed = data_fixture.create_select_option(field=select_field, value="Staff")
    form_view = data_fixture.create_form_view(table=table, public=True)
    data_fixture.create_form_view_field_option(
        form_view, text_field, enabled=True, required=required
    )
    option = data_fixture.create_form_view_field_option(
        form_view,
        select_field,
        enabled=True,
        required=False,
        include_all_select_options=False,
    )
    option.allowed_select_options.set([allowed])
    edit_field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="form_view_edit_row",
        name="Edit",
        form_view_id=form_view.id,
    )
    return (
        user,
        table,
        text_field,
        select_field,
        allowed,
        not_allowed,
        form_view,
        (edit_field),
    )


def _permanent_edit_url(table, form_view, edit_field, row):
    cell_uuid = getattr(table.get_model().objects.get(id=row.id), edit_field.db_column)
    return reverse(
        "api:database:views:form:edit_row",
        kwargs={
            "slug": form_view.slug,
            "row_token": generate_row_edit_token(
                form_view.slug, edit_field.id, str(cell_uuid)
            ),
        },
    )


@pytest.mark.django_db
def test_submit_rejects_a_select_option_the_form_does_not_allow(
    data_fixture, api_client
):
    _, _, text_field, select_field, allowed, not_allowed, form_view, _ = (
        _form_with_restricted_select(data_fixture)
    )
    url = reverse("api:database:views:form:submit", kwargs={"slug": form_view.slug})

    rejected = api_client.post(
        url,
        {text_field.db_column: "a", select_field.db_column: not_allowed.id},
        format="json",
    )
    accepted = api_client.post(
        url,
        {text_field.db_column: "a", select_field.db_column: allowed.id},
        format="json",
    )

    assert rejected.status_code == HTTP_400_BAD_REQUEST
    assert rejected.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert accepted.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_edit_rejects_a_select_option_the_form_does_not_allow(data_fixture, api_client):
    user, table, text_field, select_field, allowed, not_allowed, form_view, edit = (
        _form_with_restricted_select(data_fixture)
    )
    row = RowHandler().create_row(
        user=user, table=table, values={select_field.db_column: allowed.id}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(
        url, {select_field.db_column: not_allowed.id}, format="json"
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    row.refresh_from_db()
    assert getattr(row, f"{select_field.db_column}_id") == allowed.id


@pytest.mark.django_db
def test_edit_accepts_the_select_option_the_row_already_holds(data_fixture, api_client):
    user, table, text_field, select_field, _, not_allowed, form_view, edit = (
        _form_with_restricted_select(data_fixture)
    )
    row = RowHandler().create_row(
        user=user, table=table, values={select_field.db_column: not_allowed.id}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(
        url,
        {text_field.db_column: "Changed", select_field.db_column: not_allowed.id},
        format="json",
    )

    assert response.status_code == HTTP_200_OK
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == "Changed"
    assert getattr(row, f"{select_field.db_column}_id") == not_allowed.id


@pytest.mark.django_db
def test_edit_does_not_empty_a_required_field(data_fixture, api_client):
    user, table, text_field, _, _, _, form_view, edit = _form_with_restricted_select(
        data_fixture, required=True
    )
    row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Hello"}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(url, {text_field.db_column: ""}, format="json")

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert text_field.db_column in response.json()["detail"]
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == "Hello"


@pytest.mark.django_db
def test_edit_leaves_an_already_empty_required_field_empty(data_fixture, api_client):
    user, table, text_field, select_field, allowed, _, form_view, edit = (
        _form_with_restricted_select(data_fixture, required=True)
    )
    row = RowHandler().create_row(user=user, table=table, values={})
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(
        url,
        {text_field.db_column: "", select_field.db_column: allowed.id},
        format="json",
    )

    assert response.status_code == HTTP_200_OK
    row.refresh_from_db()
    assert getattr(row, f"{select_field.db_column}_id") == allowed.id


@pytest.mark.django_db
def test_edit_through_the_form_is_written_to_the_row_history(data_fixture, api_client):
    user, table, text_field, _, _, _, form_view, edit = _form_with_restricted_select(
        data_fixture
    )
    row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Hello"}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(url, {text_field.db_column: "Changed"}, format="json")

    assert response.status_code == HTTP_200_OK
    entry = RowHistory.objects.get(table=table, row_id=row.id)
    assert entry.action_type == "edit_form_row"
    assert entry.actor_type == "anonymous"
    assert entry.actor_id is None
    assert entry.field_names == [text_field.db_column]
    assert entry.before_values == {text_field.db_column: "Hello"}
    assert entry.after_values == {text_field.db_column: "Changed"}


@pytest.mark.django_db
def test_edit_through_the_form_is_a_plain_update_in_the_history_of_a_linked_row(
    data_fixture, api_client
):
    user, table, text_field, form_view, edit_field, _, row = _setup(data_fixture)
    other_table = data_fixture.create_database_table(user=user, database=table.database)
    data_fixture.create_text_field(table=other_table, name="Name", primary=True)
    link_field = FieldHandler().create_field(
        user, table, "link_row", name="Link", link_row_table=other_table
    )
    data_fixture.create_form_view_field_option(
        form_view, link_field, enabled=True, required=False
    )
    other_row = RowHandler().create_row(user=user, table=other_table, values={})
    url = _permanent_edit_url(table, form_view, edit_field, row)

    response = api_client.patch(
        url,
        {text_field.db_column: "Hello", link_field.db_column: [other_row.id]},
        format="json",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert RowHistory.objects.get(table=table).action_type == "edit_form_row"
    assert RowHistory.objects.get(table=other_table).action_type == "update_rows"


@pytest.mark.django_db
def test_edit_that_changes_nothing_writes_no_row_history(data_fixture, api_client):
    user, table, text_field, _, _, _, form_view, edit = _form_with_restricted_select(
        data_fixture
    )
    row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Hello"}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(url, {text_field.db_column: "Hello"}, format="json")

    assert response.status_code == HTTP_200_OK
    assert not RowHistory.objects.filter(table=table, row_id=row.id).exists()


@pytest.mark.django_db
def test_submit_without_a_value_for_a_required_field_is_a_client_error(
    data_fixture, api_client
):
    _, _, text_field, _, _, _, form_view, _ = _form_with_restricted_select(
        data_fixture, required=True
    )

    response = api_client.post(
        reverse("api:database:views:form:submit", kwargs={"slug": form_view.slug}),
        {text_field.db_column: None},
        format="json",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert text_field.db_column in response.json()["detail"]


@pytest.mark.django_db
def test_edit_does_not_empty_a_required_link_row_field(data_fixture, api_client):
    user, table, _, form_view, edit_field, _, row = _setup(data_fixture)
    other_table = data_fixture.create_database_table(user=user, database=table.database)
    data_fixture.create_text_field(table=other_table, primary=True)
    link_field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="link_row",
        name="Link",
        link_row_table=other_table,
    )
    data_fixture.create_form_view_field_option(
        form_view, link_field, enabled=True, required=True
    )
    other_row = RowHandler().create_row(user=user, table=other_table, values={})
    url = _permanent_edit_url(table, form_view, edit_field, row)

    already_empty = api_client.patch(url, {link_field.db_column: []}, format="json")
    linked = api_client.patch(
        url, {link_field.db_column: [other_row.id]}, format="json"
    )
    emptied = api_client.patch(url, {link_field.db_column: []}, format="json")

    assert already_empty.status_code == HTTP_200_OK
    assert linked.status_code == HTTP_200_OK
    assert emptied.status_code == HTTP_400_BAD_REQUEST
    assert emptied.json()["detail"][link_field.db_column][0]["code"] == "required"
    row = table.get_model().objects.get(id=row.id)
    assert [r.id for r in getattr(row, link_field.db_column).all()] == [other_row.id]


@pytest.mark.django_db
def test_edit_empties_a_field_that_is_not_required(data_fixture, api_client):
    user, table, text_field, _, _, _, form_view, edit = _form_with_restricted_select(
        data_fixture
    )
    row = RowHandler().create_row(
        user=user, table=table, values={text_field.db_column: "Hello"}
    )
    url = _permanent_edit_url(table, form_view, edit, row)

    response = api_client.patch(url, {text_field.db_column: ""}, format="json")

    assert response.status_code == HTTP_200_OK
    row.refresh_from_db()
    assert getattr(row, text_field.db_column) == ""


def _add_restricted_multiple_select(data_fixture, table, form_view):
    field = data_fixture.create_multiple_select_field(table=table, name="Tags")
    allowed = data_fixture.create_select_option(field=field, value="Red", order=1)
    not_allowed = data_fixture.create_select_option(field=field, value="Blue", order=2)
    option = data_fixture.create_form_view_field_option(
        form_view, field, enabled=True, required=False, include_all_select_options=False
    )
    option.allowed_select_options.set([allowed])
    return field, allowed, not_allowed


@pytest.mark.django_db
def test_edit_accepts_the_multiple_select_options_the_row_already_holds(
    data_fixture, api_client
):
    user, table, _, _, _, _, form_view, edit = _form_with_restricted_select(
        data_fixture
    )
    field, allowed, not_allowed = _add_restricted_multiple_select(
        data_fixture, table, form_view
    )
    values = {field.db_column: [allowed.id, not_allowed.id]}
    holds_it = RowHandler().create_row(user=user, table=table, values=values)
    lacks_it = RowHandler().create_row(user=user, table=table, values={})

    unchanged = api_client.patch(
        _permanent_edit_url(table, form_view, edit, holds_it), values, format="json"
    )
    added = api_client.patch(
        _permanent_edit_url(table, form_view, edit, lacks_it), values, format="json"
    )

    assert unchanged.status_code == HTTP_200_OK
    assert added.status_code == HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_allowed_select_options_are_accepted_by_name(data_fixture, api_client):
    user, table, _, single, allowed, not_allowed, form_view, edit = (
        _form_with_restricted_select(data_fixture)
    )
    multiple, red, blue = _add_restricted_multiple_select(
        data_fixture, table, form_view
    )
    row = RowHandler().create_row(user=user, table=table, values={})
    submit_url = reverse(
        "api:database:views:form:submit", kwargs={"slug": form_view.slug}
    )
    edit_url = _permanent_edit_url(table, form_view, edit, row)

    for send, url in ((api_client.post, submit_url), (api_client.patch, edit_url)):

        def status_of(values):
            return send(url, values, format="json").status_code

        assert status_of({single.db_column: "Allowed"}) == HTTP_200_OK
        assert status_of({multiple.db_column: ["Red"]}) == HTTP_200_OK
        assert status_of({multiple.db_column: "Red"}) == HTTP_200_OK
        assert status_of({single.db_column: "Staff"}) == HTTP_400_BAD_REQUEST
        assert status_of({multiple.db_column: ["Red", "Blue"]}) == HTTP_400_BAD_REQUEST
        assert status_of({multiple.db_column: ["Unknown"]}) == HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_select_option_name_shared_with_an_option_that_is_not_allowed(
    data_fixture, api_client
):
    user, _, _, single, allowed, not_allowed, form_view, _ = (
        _form_with_restricted_select(data_fixture)
    )
    # Saving by name picks the first option with that name, so the name is only
    # accepted when that one is allowed.
    not_allowed.value, not_allowed.order = "Same", 1
    not_allowed.save()
    allowed.value, allowed.order = "Same", 2
    allowed.save()
    url = reverse("api:database:views:form:submit", kwargs={"slug": form_view.slug})

    by_name = api_client.post(url, {single.db_column: "Same"}, format="json")
    by_id = api_client.post(url, {single.db_column: allowed.id}, format="json")

    assert by_name.status_code == HTTP_400_BAD_REQUEST
    assert by_id.status_code == HTTP_200_OK
    rows = single.table.get_model().objects.all()
    assert [getattr(r, f"{single.db_column}_id") for r in rows] == [allowed.id]

    # With the order swapped the name stands for the allowed option.
    FieldHandler().update_field(
        user=user,
        field=single,
        select_options=[
            {"id": option.id, "value": "Same", "color": option.color}
            for option in (allowed, not_allowed)
        ],
    )
    by_name = api_client.post(url, {single.db_column: "Same"}, format="json")

    assert by_name.status_code == HTTP_200_OK
    assert [getattr(r, f"{single.db_column}_id") for r in rows.all()] == [
        allowed.id,
        allowed.id,
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("reason", ["switched_off", "not_public", "trashed", "unset"])
def test_no_link_for_a_field_that_is_not_allowed_in_public_views(data_fixture, reason):
    _, _, _, form_view, edit_field, grid_view, row = _setup(data_fixture)
    if reason == "switched_off":
        edit_field.allow_public_view_edit = False
        edit_field.save()
    elif reason == "unset":
        edit_field.form_view = None
        edit_field.save()
    else:
        form_view.public = reason != "not_public"
        form_view.trashed = reason == "trashed"
        form_view.save()

    with pytest.raises(FieldDoesNotExist):
        ViewHandler().create_public_view_row_edit_url(grid_view, edit_field.id, row.id)
