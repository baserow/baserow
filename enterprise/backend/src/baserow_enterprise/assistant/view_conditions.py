from typing import Literal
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
    "return no changes. Explain the result briefly in the supplied response_language. "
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
        changes.summary, changed=True, changed_filter_ids=changed_filter_ids
    )


class RowColorRule(BaseModel):
    color: OptionColor
    operator: Literal["AND", "OR"] = "AND"
    filters: list[ViewFilterItemCreate]


row_color_agent = Agent(
    name="add_row_color",
    output_type=RowColorRule,
    retries=3,
    instructions="Design one new conditional row color rule. Only return an empty filters list "
    "if the user explicitly requests a color for every row. " + FILTER_FORMAT,
)


def row_color(ctx, prompt, view_id, profile):
    view = get_view(ctx, view_id)
    CoreHandler().check_permissions(
        ctx.user,
        CreateViewDecorationOperationType.type,
        workspace=ctx.workspace,
        context=view,
    )
    rule = generate(
        row_color_agent, profile, prompt, table=table_schema(ctx, view.table_id)
    )
    fields = {f.id: f for f in view.table.field_set.all()}
    filters = []
    for condition in rule.filters:
        field, op, value = resolve_view_filter(fields, condition, ctx.timezone)
        filters.append(
            {
                "id": str(uuid4()),
                "field": field.id,
                "type": op,
                "value": value,
                "group": None,
            }
        )
    return editor_result(
        _("Prepared a conditional row color rule."),
        color_rule={
            "id": str(uuid4()),
            "color": rule.color,
            "operator": rule.operator,
            "filters": filters,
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
        if action in ("edit_view_sorts", "edit_view_group_bys"):
            return edit_ordering(
                ctx, request, view_id, profile, grouping=action == "edit_view_group_bys"
            )
        if action == "add_row_color":
            return row_color(ctx, request, view_id, profile)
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
