"""Plan and apply an inline sort or group-by edit to one database view."""

from typing import Literal

from django.db import transaction
from django.utils.translation import gettext as _

from pydantic import Field
from pydantic_ai import Agent, PromptedOutput

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.operations import (
    CreateFieldOperationType,
    ListFieldsOperationType,
)
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.tools.fields import (
    FieldItemCreate,
    create_fields_in_table,
)
from baserow.contrib.database.tools.views import get_view
from baserow.contrib.database.views.actions import (
    CreateViewGroupByActionType,
    CreateViewSortActionType,
    DeleteViewGroupByActionType,
    DeleteViewSortActionType,
    PrioritizeViewGroupBysActionType,
    PrioritizeViewSortsActionType,
    UpdateViewGroupByActionType,
    UpdateViewSortActionType,
)
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.models import (
    DEFAULT_SORT_TYPE_KEY,
    View,
    ViewGroupBy,
)
from baserow.contrib.database.views.operations import (
    CreateViewGroupByOperationType,
    CreateViewSortOperationType,
)
from baserow.contrib.database.views.registries import view_ownership_type_registry
from baserow.core.handler import CoreHandler
from baserow.core.tools.types import BaseModel
from baserow_enterprise.assistant.exceptions import EditorGenerationFailed
from baserow_enterprise.assistant.tools.database.agents import get_formula_type_tool
from baserow_premium.prompts import get_formula_docs

from .view_utils import editor_result, generate

# Match the soft limit in the grid grouping menu, including legacy views above it.
MAX_GROUP_BYS = 5


class TableFieldDefinition(FieldItemCreate):
    type: Literal[
        "text",
        "long_text",
        "email",
        "url",
        "phone_number",
        "number",
        "rating",
        "boolean",
        "date",
        "single_select",
        "multiple_select",
        "file",
        "formula",
    ]


class OrderingRule(BaseModel):
    field: int | TableFieldDefinition = Field(
        description="Existing table field ID, or a new column definition only when needed."
    )
    order: Literal["ASC", "DESC"]
    sort_type: Literal["default", "order"] | None = Field(
        default=None,
        description="Omit to keep the current sort type. 'order' means select option order.",
    )


class OrderingPlan(BaseModel):
    rules: list[OrderingRule] | None = Field(
        description="Complete final list, highest priority first. Keep unaffected rules. "
        "Use [] to clear or null when the request cannot be fulfilled."
    )
    summary: str


def _state(rules):
    return list(rules.values("id", "field_id", "order", "type"))


def ordering_context(ctx, view, grouping):
    core = CoreHandler()
    core.check_permissions(
        ctx.user,
        ListFieldsOperationType.type,
        workspace=ctx.workspace,
        context=view.table,
    )
    core.check_permissions(
        ctx.user,
        (
            CreateViewGroupByOperationType if grouping else CreateViewSortOperationType
        ).type,
        workspace=ctx.workspace,
        context=view,
    )
    handler = ViewHandler()
    rules = (handler.list_group_bys if grouping else handler.list_sorts)(
        ctx.user, view.id
    )
    fields = editor_fields(ctx, view)
    before = _state(rules)
    if any(rule["field_id"] not in fields for rule in before):
        raise EditorGenerationFailed()
    schema = []
    for field in fields.values():
        field_type = field_type_registry.get_by_model(field)
        can_use = (
            field_type.check_can_group_by if grouping else field_type.check_can_order_by
        )
        schema.append(
            {
                "id": field.id,
                "name": field.name,
                "type": field_type.type,
                "formula_type": getattr(field, "formula_type", None),
                "can_use_directly": can_use(field, DEFAULT_SORT_TYPE_KEY),
            }
        )
    return (
        rules,
        {
            "fields": schema,
            "current_rules": before,
            "operation": "group by" if grouping else "sort",
            "can_create_fields": core.check_permissions(
                ctx.user,
                CreateFieldOperationType.type,
                workspace=ctx.workspace,
                context=view.table,
                raise_permission_exceptions=False,
            ),
        },
    )


@transaction.atomic
def apply_ordering(ctx, view, grouping, rules, before, plan):
    if grouping and len(plan) > max(MAX_GROUP_BYS, len(before)):
        raise EditorGenerationFailed()
    table = view.table
    if any(isinstance(item.field, TableFieldDefinition) for item in plan):
        table = TableHandler().get_table_for_update(table.id)
        CoreHandler().check_permissions(
            ctx.user,
            CreateFieldOperationType.type,
            workspace=ctx.workspace,
            context=table,
        )
    view = ViewHandler().get_view_for_update(
        ctx.user,
        view.id,
        base_queryset=View.objects.select_for_update(of=("self",), no_key=True),
    )
    rules = rules.select_for_update(of=("self",))
    if _state(rules) != before:
        raise EditorGenerationFailed()

    fields = editor_fields(ctx, view)
    existing = {rule.field_id: rule for rule in rules}
    if existing.keys() - fields.keys():
        raise EditorGenerationFailed()
    update = UpdateViewGroupByActionType if grouping else UpdateViewSortActionType
    delete = DeleteViewGroupByActionType if grouping else DeleteViewSortActionType
    reorder = (
        PrioritizeViewGroupBysActionType if grouping else PrioritizeViewSortsActionType
    )
    desired = []
    changed_ids = set()
    created_fields = []
    for item in plan:
        if isinstance(item.field, TableFieldDefinition):
            field = create_editor_field(ctx, table, item.field)
            created_fields.append(field.name)
        elif (field := fields.get(item.field)) is None:
            raise EditorGenerationFailed()
        if rule := existing.get(field.id):
            if rule.id in desired:
                raise EditorGenerationFailed()
            if item.order != rule.order or item.sort_type not in (None, rule.type):
                update.do(ctx.user, rule, order=item.order, sort_type=item.sort_type)
                changed_ids.add(rule.id)
        else:
            if grouping:
                rule = CreateViewGroupByActionType.do(
                    ctx.user,
                    view,
                    field,
                    item.order,
                    ViewGroupBy._meta.get_field("width").get_default(),
                    item.sort_type,
                )
            else:
                rule = CreateViewSortActionType.do(
                    ctx.user, view, field, item.order, item.sort_type
                )
            existing[field.id] = rule
            changed_ids.add(rule.id)
        desired.append(rule.id)

    removed = [rule for rule in existing.values() if rule.id not in desired]
    # Undo recreates deleted rules at the end, in reverse deletion order.
    order = desired + [rule.id for rule in removed]
    current = list(rules.values_list("id", flat=True))
    if current != order:
        reorder.do(ctx.user, view, order)
        changed_ids.update(pk for i, pk in enumerate(desired) if current[i] != pk)
    for rule in reversed(removed):
        delete.do(ctx.user, rule)
    return bool(changed_ids or removed), list(changed_ids), created_fields


def editor_fields(ctx, view):
    table = view.table
    ownership = view_ownership_type_registry.get(view.ownership_type)
    queryset = ownership.enhance_list_fields_queryset(
        ctx.user, view, table.field_set.all()
    )
    return {f.id: f for f in FieldHandler().get_fields(table, base_queryset=queryset)}


def create_editor_field(ctx, table, reference):
    if table.field_set.filter(name__iexact=reference.name).exists():
        raise EditorGenerationFailed()
    if reference.type == "formula":
        get_formula_type_tool(ctx.user, ctx.workspace)(
            table.id, reference.name, reference.formula or ""
        )
    created, errors = create_fields_in_table(ctx, table, [reference])
    if errors or len(created) != 1:
        raise EditorGenerationFailed()
    return FieldHandler().get_field(created[0].id).specific


ordering_agent = Agent(
    name="edit_view_ordering",
    output_type=PromptedOutput(OrderingPlan),
    retries=3,
    instructions="Edit only the requested sort or group-by rules. Reuse existing fields. "
    "Keep the priority, direction and sort type of unaffected rules. Add a field only "
    "if necessary and allowed. For derived values use a database formula over existing "
    "columns. Never invent row values. A view can have up to five group-by levels. "
    "Summarize the ordering change in the supplied language. Baserow lists any added fields.",
)


def edit_ordering(ctx, prompt, view_id, profile, *, grouping):
    view = get_view(ctx, view_id)
    rules, context = ordering_context(ctx, view, grouping)
    plan = generate(
        ordering_agent,
        profile,
        prompt,
        **context,
        formula_reference=get_formula_docs(),
        response_language=ctx.user.profile.language,
    )
    if plan.rules is None:
        return editor_result(plan.summary)
    changed, rule_ids, created_fields = apply_ordering(
        ctx, view, grouping, rules, context["current_rules"], plan.rules
    )
    summary = plan.summary
    if created_fields:
        summary += " " + _("Added fields: %(fields)s.") % {
            "fields": ", ".join(created_fields)
        }
    return editor_result(summary, changed=changed, changed_rule_ids=rule_ids)
