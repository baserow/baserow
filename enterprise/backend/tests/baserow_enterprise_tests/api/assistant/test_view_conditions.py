from unittest.mock import patch

import pytest

from baserow.contrib.database.tools.views import ViewFilterItemCreate
from baserow.contrib.database.views.models import ViewFilter
from baserow_enterprise.assistant import view_conditions
from baserow_enterprise.assistant.view_conditions import (
    FilterChanges,
    FilterEdit,
    RowColorEdit,
    RowColorFilterEdit,
    RowColorRemoval,
    RowColorRule,
)

pytestmark = pytest.mark.django_db


def test_edit_blank_filter_on_a_text_formula(editor, enterprise_data_fixture):
    table, title, view, post = editor
    title.primary = False
    title.save()
    name = enterprise_data_fixture.create_formula_field(
        table=table, name="Name", primary=True, formula="field('Title')"
    )
    existing = enterprise_data_fixture.create_view_filter(
        view=view, field=name, type="equal", value=""
    )
    edit = FilterEdit(
        filter_id=existing.id,
        condition=ViewFilterItemCreate(
            field_id=name.id, type="text", operator="contains", value="propose"
        ),
    )
    with patch.object(
        view_conditions,
        "generate",
        return_value=FilterChanges(update=[edit], summary="Updated."),
    ):
        response = post(
            "edit_view_filters", view_id=view.id, prompt="name containing propose"
        )
    assert response.status_code == 200, response.data
    assert response.json()["result"]["filter_changes"] == {
        "added": 0,
        "updated": 1,
        "removed": 0,
        "operator": None,
    }
    saved = ViewFilter.objects.get(view=view)
    assert (saved.id, saved.field_id, saved.type, saved.value) == (
        existing.id,
        name.id,
        "contains",
        "propose",
    )


def test_rejects_edit_if_filters_changed_during_generation(
    editor, enterprise_data_fixture
):
    _, field, view, post = editor
    existing = enterprise_data_fixture.create_view_filter(
        view=view, field=field, value="old"
    )

    def generate(*args, **kwargs):
        ViewFilter.objects.filter(pk=existing.pk).update(value="manual edit")
        return FilterChanges(remove=[existing.pk], summary="Removed.")

    with patch.object(view_conditions, "generate", side_effect=generate):
        response = post("edit_view_filters", view_id=view.id)
    assert response.status_code == 400
    existing.refresh_from_db()
    assert existing.value == "manual edit"


def test_cannot_generate_for_another_workspace(editor, enterprise_data_fixture):
    _, _, _, post = editor
    other = enterprise_data_fixture.create_grid_view()
    with patch.object(view_conditions, "generate") as generate:
        response = post(
            "edit_view_filters",
            view_id=other.id,
        )
    assert response.status_code == 400
    assert response.data["error"] == "ERROR_USER_NOT_IN_GROUP"
    generate.assert_not_called()


def test_row_color_uses_current_views_fields_without_filtering_its_rows(editor):
    _, field, view, post = editor
    design = RowColorRule(
        color="red",
        filters=[
            ViewFilterItemCreate(
                field_id=field.id, type="text", operator="contains", value="urgent"
            )
        ],
    )
    with patch.object(view_conditions, "generate", return_value=design):
        response = post("edit_row_colors", view_id=view.id, colors=[])
    assert response.status_code == 200, response.data
    rule = response.data["result"]["color_rule"]
    assert rule["color"] == "red"
    (condition,) = rule["filters"]
    assert (condition["field"], condition["type"], condition["value"]) == (
        field.id,
        "contains",
        "urgent",
    )
    assert not ViewFilter.objects.filter(view=view).exists()


@pytest.fixture
def color_rule(editor):
    _, field, _, _ = editor
    return {
        "id": "rule",
        "color": "green",
        "operator": "AND",
        "filters": [
            {
                "id": condition_id,
                "field": field.id,
                "type": "contains",
                "value": condition_id,
                "group": "group",
            }
            for condition_id in ("web", "app")
        ],
        "filter_groups": [{"id": "group", "filter_type": "OR", "parent_group": None}],
    }


def test_row_color_edit_keeps_what_was_not_asked_to_change(editor, color_rule):
    _, field, view, post = editor
    web = color_rule["filters"][0]
    edit = RowColorEdit(
        rule_id="rule",
        color="orange",
        update=[
            RowColorFilterEdit(
                filter_id="web",
                condition=ViewFilterItemCreate(
                    field_id=field.id, type="text", operator="equal", value="site"
                ),
            )
        ],
        remove=["app"],
    )
    with patch.object(view_conditions, "generate", return_value=edit) as generate:
        response = post("edit_row_colors", view_id=view.id, colors=[color_rule])
    assert response.status_code == 200, response.data
    assert generate.call_args.kwargs["color_rules"] == [color_rule]
    assert response.data["result"]["color_rule"] == {
        **color_rule,
        "color": "orange",
        "filters": [{**web, "type": "equal", "value": "site"}],
    }


def test_row_color_removal_names_the_rule(editor, color_rule):
    _, _, view, post = editor
    removal = RowColorRemoval(rule_id="rule")
    with patch.object(view_conditions, "generate", return_value=removal):
        response = post("edit_row_colors", view_id=view.id, colors=[color_rule])
    assert response.data["result"] == {"removed_color_rule_id": "rule"}


@pytest.mark.parametrize(
    "change",
    [
        RowColorRemoval(rule_id="unknown"),
        RowColorEdit(rule_id="unknown", color="red"),
        RowColorEdit(rule_id="rule", remove=["unknown"]),
        RowColorEdit(rule_id="rule", remove=["web", "web"]),
        RowColorEdit(rule_id="rule", color="green"),
    ],
)
def test_rejects_an_unusable_row_color_change(editor, color_rule, change):
    _, _, view, post = editor
    with patch.object(view_conditions, "generate", return_value=change):
        response = post("edit_row_colors", view_id=view.id, colors=[color_rule])
    assert response.status_code == 400
