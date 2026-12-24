from copy import deepcopy
from typing import Any, Literal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from pydantic import Field
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.exceptions import AgentRunError

from baserow.contrib.database.tools.fields import OptionColor
from baserow.contrib.database.tools.views import (
    ViewFilterItemCreate,
    create_view_filter,
    get_view,
    resolve_view_filter,
)
from baserow.contrib.database.views.actions import (
    DeleteViewFilterActionType,
    UpdateViewActionType,
    UpdateViewFilterActionType,
)
from baserow.contrib.database.views.exceptions import (
    ViewFilterNotSupported,
    ViewFilterTypeNotAllowedForField,
    ViewGroupByFieldNotSupported,
    ViewGroupByNotSupported,
    ViewSortFieldNotSupported,
    ViewSortNotSupported,
)
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.operations import (
    CreateViewDecorationOperationType,
    CreateViewFilterOperationType,
    ListViewFilterOperationType,
)
from baserow.core.handler import CoreHandler
from baserow.core.tools.errors import ToolInputError
from baserow.core.tools.types import BaseModel

from .exceptions import EditorGenerationFailed
from .view_ordering import edit_ordering
from .view_utils import FILTER_FORMAT, editor_result, generate, table_schema


class FilterEdit(BaseModel):
    filter_id: int
    condition: ViewFilterItemCreate


class FilterChanges(BaseModel):
    operator: Literal["AND", "OR"] | None = Field(
        default=None, description="Change the top-level operator only when requested."
    )
    add: list[ViewFilterItemCreate] = Field(default_factory=list)
    update: list[FilterEdit] = Field(default_factory=list)
    remove: list[int] = Field(default_factory=list)
    summary: str


filters_agent = Agent(
    name="edit_view_filters",
    output_type=FilterChanges,
    retries=3,
    instructions="Edit only the requested conditions of this database view. Added "
    "conditions go at the root. Reuse an existing blank condition for the requested "
    "field. Updates keep their group. For an unsupported request "
    "return no changes. Write the summary in the supplied response_language, as one "
    "short sentence in plain words: what changed, or why nothing did. Name fields and "
    "values, never IDs or internal terms such as root, condition or operator. "
    + FILTER_FORMAT,
)


def _filter_state(view):
    return {
        "operator": view.filter_type,
        "groups": list(
            view.filter_groups.order_by("id").values(
                "id", "parent_group_id", "filter_type"
            )
        ),
        "filters": list(
            view.viewfilter_set.order_by("id").values(
                "id", "group_id", "field_id", "type", "value"
            )
        ),
    }


def _edit_filters(ctx, prompt, view_id, profile):
    view = get_view(ctx, view_id)
    for operation in (ListViewFilterOperationType, CreateViewFilterOperationType):
        CoreHandler().check_permissions(
            ctx.user, operation.type, workspace=ctx.workspace, context=view
        )
    before = _filter_state(view)
    changes = generate(
        filters_agent,
        profile,
        prompt,
        table=table_schema(ctx, view.table_id),
        view={**before, "name": view.name},
        response_language=ctx.user.profile.language,
    )
    change_operator = (
        changes.operator is not None and changes.operator != view.filter_type
    )
    if not (changes.add or changes.update or changes.remove or change_operator):
        return editor_result(changes.summary)
    with transaction.atomic():
        view = ViewHandler().get_view_for_update(ctx.user, view_id)
        filters = {f.id: f for f in view.viewfilter_set.select_for_update(of=("self",))}
        if before != _filter_state(view):
            raise EditorGenerationFailed()
        touched = [e.filter_id for e in changes.update] + changes.remove
        if len(set(touched)) != len(touched) or not set(touched).issubset(filters):
            raise EditorGenerationFailed()
        fields = {f.id: f for f in view.table.field_set.all()}
        if change_operator:
            UpdateViewActionType.do(
                ctx.user, view.specific, filter_type=changes.operator
            )
        changed_filter_ids = [
            create_view_filter(ctx.user, view, fields, condition, ctx.timezone).id
            for condition in changes.add
        ]
        for edit in changes.update:
            field, op, value = resolve_view_filter(fields, edit.condition, ctx.timezone)
            UpdateViewFilterActionType.do(
                ctx.user, filters[edit.filter_id], field, op, value
            )
            changed_filter_ids.append(edit.filter_id)
        for pk in changes.remove:
            DeleteViewFilterActionType.do(ctx.user, filters[pk])
    return editor_result(
        changes.summary,
        changed=True,
        changed_filter_ids=changed_filter_ids,
        filter_changes={
            "added": len(changes.add),
            "updated": len(changes.update),
            "removed": len(changes.remove),
            "operator": changes.operator if change_operator else None,
        },
    )


class RowColorRule(BaseModel):
    """Add a new color rule."""

    color: OptionColor
    operator: Literal["AND", "OR"] = "AND"
    filters: list[ViewFilterItemCreate]


class RowColorFilterEdit(BaseModel):
    filter_id: str
    condition: ViewFilterItemCreate


class RowColorEdit(BaseModel):
    """Change an existing color rule. Whatever is left out stays as it is."""

    rule_id: str
    color: OptionColor | None = None
    operator: Literal["AND", "OR"] | None = None
    add: list[ViewFilterItemCreate] = Field(default_factory=list)
    update: list[RowColorFilterEdit] = Field(default_factory=list)
    remove: list[str] = Field(
        default_factory=list, description="IDs of the conditions to remove."
    )


class RowColorRemoval(BaseModel):
    """Remove an existing color rule."""

    rule_id: str


row_colors_agent = Agent(
    name="edit_row_colors",
    output_type=[RowColorRule, RowColorEdit, RowColorRemoval],
    retries=3,
    instructions="Add, change or remove one conditional row color rule. The first "
    "matching rule in color_rules colors a row. Change an existing rule when the "
    "request refers to one, e.g. the rule made in previous_turns; otherwise add a "
    "new one. An existing rule without conditions is the default color of all other "
    "rows, not an empty rule to fill in: keep it and add a new rule, unless the "
    "request is about the default color. Only leave a rule without conditions if the "
    "user explicitly requests a color for every row. " + FILTER_FORMAT,
)


def _edit_color_rule(
    rule: dict[str, Any],
    edit: RowColorEdit,
    fields: dict[int, Any],
    timezone: str | None,
) -> dict[str, Any]:
    """
    Applies an edit to a copy of a color rule. Edited conditions keep their group.

    :param rule: The current color rule.
    :param edit: The changes to make.
    :param fields: Mapping of field ID to field instance for the table.
    :param timezone: The timezone of date conditions.
    :return: The changed rule.
    :raises EditorGenerationFailed: If the edit names unknown or repeated conditions,
        or changes nothing.
    """

    edited = deepcopy(rule)
    conditions = {condition["id"]: condition for condition in edited["filters"]}
    touched = [item.filter_id for item in edit.update] + edit.remove
    if len(set(touched)) != len(touched) or not set(touched).issubset(conditions):
        raise EditorGenerationFailed()
    edited["color"] = edit.color or edited["color"]
    edited["operator"] = edit.operator or edited["operator"]
    for item in edit.update:
        conditions[item.filter_id].update(
            _color_condition(fields, item.condition, timezone)
        )
    edited["filters"] = [
        condition
        for condition in edited["filters"]
        if condition["id"] not in edit.remove
    ] + _new_color_conditions(fields, edit.add, timezone)
    if edited == rule:
        raise EditorGenerationFailed()
    return edited


def _color_condition(
    fields: dict[int, Any], condition: ViewFilterItemCreate, timezone: str | None
) -> dict[str, Any]:
    field, op, value = resolve_view_filter(fields, condition, timezone)
    return {"field": field.id, "type": op, "value": value}


def _new_color_conditions(
    fields: dict[int, Any], conditions: list[ViewFilterItemCreate], timezone: str | None
) -> list[dict[str, Any]]:
    return [
        {
            "id": str(uuid4()),
            "group": None,
            **_color_condition(fields, condition, timezone),
        }
        for condition in conditions
    ]


def _edit_row_colors(ctx, prompt, view_id, colors, profile):
    view = get_view(ctx, view_id)
    CoreHandler().check_permissions(
        ctx.user,
        CreateViewDecorationOperationType.type,
        workspace=ctx.workspace,
        context=view,
    )
    change = generate(
        row_colors_agent,
        profile,
        prompt,
        table=table_schema(ctx, view.table_id),
        color_rules=colors,
    )
    fields = {f.id: f for f in view.table.field_set.all()}
    if isinstance(change, (RowColorEdit, RowColorRemoval)):
        rule = next((rule for rule in colors if rule["id"] == change.rule_id), None)
        if rule is None:
            raise EditorGenerationFailed()
        if isinstance(change, RowColorRemoval):
            return editor_result(
                _("Prepared the removal of a row color rule."),
                removed_color_rule_id=rule["id"],
            )
        return editor_result(
            _("Prepared a change to a row color rule."),
            color_rule=_edit_color_rule(rule, change, fields, ctx.timezone),
        )
    return editor_result(
        _("Prepared a conditional row color rule."),
        color_rule={
            "id": str(uuid4()),
            "color": change.color,
            "operator": change.operator,
            "filters": _new_color_conditions(fields, change.filters, ctx.timezone),
            "filter_groups": [],
        },
    )


def run_view_action(action, ctx, prompt, parameters, profile):
    view_id = parameters["view_id"]
    request = {
        "message": prompt,
        "previous_turns": parameters.get("previous_turns", []),
    }
    try:
        if action == "edit_row_colors":
            return _edit_row_colors(
                ctx, request, view_id, parameters["colors"], profile
            )
        if action in ("edit_view_sorts", "edit_view_group_bys"):
            return edit_ordering(
                ctx, request, view_id, profile, grouping=action == "edit_view_group_bys"
            )
        if action == "edit_view_filters":
            return _edit_filters(ctx, request, view_id, profile)
    except (
        AgentRunError,
        TimeoutError,
        ModelRetry,
        ToolInputError,
        ViewFilterNotSupported,
        ViewGroupByFieldNotSupported,
        ViewGroupByNotSupported,
        ViewSortFieldNotSupported,
        ViewSortNotSupported,
        ViewFilterTypeNotAllowedForField,
        ValidationError,
    ) as exc:
        raise EditorGenerationFailed() from exc
    raise ValueError(f"Unsupported assistant action: {action}")
