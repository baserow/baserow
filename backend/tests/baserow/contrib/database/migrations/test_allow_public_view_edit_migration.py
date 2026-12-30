from importlib import import_module

from django.apps import apps

import pytest

from baserow.contrib.database.fields.handler import FieldHandler

allow_fields_shown_in_public_views = import_module(
    "baserow.contrib.database.migrations."
    "0234_formvieweditrowfield_allow_public_view_edit"
).allow_fields_shown_in_public_views


def _edit_field(data_fixture, user, table, form_public=True):
    form_view = data_fixture.create_form_view(table=table, public=form_public)
    return FieldHandler().create_field(
        user=user,
        table=table,
        type_name="form_view_edit_row",
        name=f"Edit {form_view.id}",
        form_view_id=form_view.id,
    )


@pytest.mark.django_db
def test_only_fields_with_a_working_link_in_a_public_view_are_switched_on(
    data_fixture,
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    shown_in_grid = _edit_field(data_fixture, user, table)
    shown_in_gallery = _edit_field(data_fixture, user, table)
    hidden = _edit_field(data_fixture, user, table)
    form_not_public = _edit_field(data_fixture, user, table, form_public=False)
    in_private_view = _edit_field(data_fixture, user, table)

    public_grid = data_fixture.create_grid_view(
        table=table, public=True, create_options=False
    )
    private_grid = data_fixture.create_grid_view(
        table=table, public=False, create_options=False
    )
    public_gallery = data_fixture.create_gallery_view(
        table=table, public=True, create_options=False
    )
    for field in (shown_in_grid, form_not_public):
        data_fixture.create_grid_view_field_option(public_grid, field, hidden=False)
    data_fixture.create_grid_view_field_option(public_grid, hidden, hidden=True)
    data_fixture.create_grid_view_field_option(
        private_grid, in_private_view, hidden=False
    )
    data_fixture.create_gallery_view_field_option(
        public_gallery, shown_in_gallery, hidden=False
    )

    allow_fields_shown_in_public_views(
        apps,
        [
            ("database", "GridViewFieldOptions", "grid_view"),
            ("database", "GalleryViewFieldOptions", "gallery_view"),
        ],
    )

    def allowed(field):
        field.refresh_from_db()
        return field.allow_public_view_edit

    assert allowed(shown_in_grid) is True
    assert allowed(shown_in_gallery) is True
    assert allowed(hidden) is False
    assert allowed(form_not_public) is False
    assert allowed(in_private_view) is False
