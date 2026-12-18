from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from baserow.contrib.database.action.scopes import (
    TableActionScopeType,
    ViewActionScopeType,
)
from baserow.core.action.handler import ActionHandler
from baserow_enterprise.api.assistant import views as assistant_views
from baserow_enterprise.assistant import view_ordering
from baserow_enterprise.assistant.view_ordering import OrderingPlan

pytestmark = pytest.mark.django_db


@pytest.mark.undo_redo
@pytest.mark.parametrize("grouping", [False, True], ids=["sort", "group_by"])
def test_ordering_with_new_field_is_one_undoable_change(
    editor, enterprise_data_fixture, api_client, grouping
):
    table, title, view, post = editor
    stage = enterprise_data_fixture.create_single_select_field(
        table=table, name="Stage"
    )
    if grouping:
        create = enterprise_data_fixture.create_view_group_by
        rules = view.viewgroupby_set
        action = "edit_view_group_bys"
        settings = {"width": 321}
        support = {
            "name": "Initial",
            "type": "formula",
            "formula": "left(field('Title'), 1)",
        }
    else:
        create = enterprise_data_fixture.create_view_sort
        rules = view.viewsort_set
        action = "edit_view_sorts"
        settings = {}
        support = {"name": "Priority", "type": "number"}
    first = create(view=view, field=title)
    kept = create(view=view, field=stage, type="order", **settings)
    plan = OrderingPlan(
        rules=[
            {"field": support, "order": "ASC"},
            {"field": stage.id, "order": "DESC"},
        ],
        summary="Updated.",
    )
    group_id = uuid4()
    api_client.credentials(
        HTTP_CLIENTSESSIONID="ordering", HTTP_CLIENTUNDOREDOACTIONGROUPID=str(group_id)
    )

    def respond(messages, info):
        assert not info.function_tools
        return ModelResponse(parts=[TextPart(plan.model_dump_json())])

    with patch.object(assistant_views, "resolve_assistant_model") as resolve:
        profile = resolve.return_value
        profile.create_model.return_value = FunctionModel(respond)
        profile.get_settings.return_value = {}
        response = post(action, view_id=view.id)
    assert response.status_code == 200, response.data
    assert response.data["changed"]
    assert support["name"] in response.data["summary"]
    new_field = table.field_set.get(name=support["name"]).specific
    if grouping:
        assert new_field.formula == support["formula"]
    assert list(rules.values_list("field_id", "order", "type")) == [
        (new_field.id, "ASC", "default"),
        (stage.id, "DESC", "order"),
    ]
    assert rules.get(field=stage).pk == kept.pk
    if grouping:
        assert rules.get(field=stage).width == 321

    undone = ActionHandler.undo(
        response.wsgi_request.user,
        [TableActionScopeType.value(table.id), ViewActionScopeType.value(view.id)],
        "ordering",
        expected_group_id=group_id,
    )
    assert undone and all(not action.error for action in undone)
    assert not table.field_set.filter(pk=new_field.pk).exists()
    assert list(rules.values_list("id", "field_id", "order")) == [
        (first.id, title.id, "ASC"),
        (kept.id, stage.id, "ASC"),
    ]


def test_ordering_rolls_back_new_fields_if_later_rule_fails(
    editor, enterprise_data_fixture
):
    table, title, view, post = editor
    other = enterprise_data_fixture.create_text_field()
    plan = OrderingPlan(
        rules=[
            {"field": {"name": "Rank", "type": "number"}, "order": "DESC"},
            {"field": other.id, "order": "ASC"},
        ],
        summary="Updated.",
    )
    with patch.object(view_ordering, "generate", return_value=plan):
        response = post("edit_view_sorts", view_id=view.id)
    assert response.status_code == 400
    assert not view.viewsort_set.exists()
    assert list(table.field_set.values_list("id", flat=True)) == [title.id]


def test_editing_view_rules_does_not_grant_field_creation(editor, monkeypatch):
    from baserow.contrib.database.fields.operations import CreateFieldOperationType
    from baserow.core.exceptions import PermissionDenied
    from baserow.core.handler import CoreHandler

    table, title, view, post = editor
    check = CoreHandler.check_permissions

    def deny_field_creation(self, user, operation, *args, **kwargs):
        if operation == CreateFieldOperationType.type:
            if kwargs.get("raise_permission_exceptions", True):
                raise PermissionDenied()
            return False
        return check(self, user, operation, *args, **kwargs)

    monkeypatch.setattr(CoreHandler, "check_permissions", deny_field_creation)
    for field in [title.id, {"name": "Rank", "type": "number"}]:
        plan = OrderingPlan(
            rules=[{"field": field, "order": "DESC"}], summary="Sorted."
        )
        with patch.object(view_ordering, "generate", return_value=plan) as generate:
            response = post("edit_view_sorts", view_id=view.id)
        assert not generate.call_args.kwargs["can_create_fields"]
        assert response.status_code == (200 if field == title.id else 401), (
            response.data
        )
    assert list(table.field_set.values_list("id", flat=True)) == [title.id]
    assert view.viewsort_set.get().field_id == title.id


def test_ordering_rejects_a_concurrent_change(editor, enterprise_data_fixture):
    _, title, view, post = editor

    def change_view(*args, **kwargs):
        enterprise_data_fixture.create_view_sort(view=view, field=title)
        return OrderingPlan(rules=[], summary="Cleared.")

    with patch.object(view_ordering, "generate", side_effect=change_view):
        response = post("edit_view_sorts", view_id=view.id)
    assert response.status_code == 400
    assert view.viewsort_set.get().field_id == title.id
