"""
Node tools shared by the clients that act for a user.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from pydantic import Field

from baserow.contrib.automation.nodes.access import (
    AutomationNodeAccess,
    visible_schema,
)
from baserow.contrib.automation.nodes.actions import (
    CreateAutomationNodeActionType,
    DeleteAutomationNodeActionType,
    UpdateAutomationNodeActionType,
)
from baserow.contrib.automation.nodes.exceptions import AutomationNodeDoesNotExist
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.operations import (
    ReadAutomationNodeOperationType,
)
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.nodes.service import AutomationNodeService
from baserow.contrib.automation.tools.formulas import formula_error
from baserow.contrib.automation.tools.types import (
    ActionNodeCreate,
    NodeRefs,
    NodeUpdate,
    ServiceValues,
    TriggerNodeCreate,
)
from baserow.contrib.automation.tools.workflows import get_workflow_in_workspace
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.database.fields.models import Field as DatabaseField
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.table.models import Table
from baserow.core.exceptions import PermissionException
from baserow.core.graph.types import GraphPointPosition
from baserow.core.handler import CoreHandler
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.errors import item_error_message


def get_node_in_workspace(ctx: ToolContext, node_id: int) -> AutomationNode:
    """
    Get a node of a workflow in the context's workspace.

    :raises AutomationNodeDoesNotExist: When the node is missing, trashed or in
        another workspace.
    :raises PermissionException: When the user may not read it.
    """

    node = AutomationNodeHandler().get_node(
        node_id,
        base_queryset=AutomationNode.objects.filter(
            workflow__automation__workspace=ctx.workspace
        ),
    )
    CoreHandler().check_permissions(
        ctx.user,
        ReadAutomationNodeOperationType.type,
        workspace=ctx.workspace,
        context=node,
    )
    return node


# The output a container's child is listed under: it runs inside the container,
# not after it.
CHILD_OUTPUT = "child"


def nodes_in_order(
    user: AbstractUser,
    workflow: AutomationWorkflow,
    nodes: Iterable[AutomationNode] | None = None,
) -> list[tuple[AutomationNode, AutomationNode | None, str]]:
    """
    The nodes of a workflow in execution order: the trigger, then each node after
    the one before it, a container's children before the nodes that follow it.

    :param nodes: The nodes of the workflow, when already read. Otherwise they are
        read with the user's permissions.
    :returns: Each node with the node it follows (None for the trigger) and the
        output of that node it is attached to ("" for the default one).
    """

    if nodes is None:
        nodes = AutomationNodeService().get_nodes(user, workflow)
    return [
        (
            node,
            previous,
            CHILD_OUTPUT if position == GraphPointPosition.CHILD else output,
        )
        for node, previous, position, output in (
            workflow.get_graph().get_positions_in_execution_order(nodes)
        )
    ]


def router_edges(node: AutomationNode) -> list[dict[str, str]]:
    """The branches of a router node in order, empty for other nodes."""

    if node.get_type().type != "router":
        return []
    return [
        {"label": edge.label, "uid": str(edge.uid)}
        for edge in node.service.specific.edges.all()
    ]


def _compact_properties(schema: dict[str, Any]) -> dict[str, Any]:
    properties = {}
    for key, prop in (schema.get("properties") or {}).items():
        entry = {"title": prop.get("title", key), "type": prop.get("type")}
        if prop.get("type") == "object" and prop.get("properties"):
            entry["properties"] = _compact_properties(prop)
        elif prop.get("type") == "array" and isinstance(prop.get("items"), dict):
            items = prop["items"]
            if items.get("properties"):
                entry["items"] = _compact_properties(items)
        properties[key] = entry
    return properties


def formula_path(node: AutomationNode) -> str:
    """
    The formula path to a node's data: ``previous_node.<id>.0`` for a node that
    outputs a list of rows, else ``previous_node.<id>``.
    """

    service = node.service.specific
    path = f"previous_node.{node.id}"
    return path + ".0" if service.get_type().returns_list(service) else path


def output_schema(node: AutomationNode, access: AutomationNodeAccess) -> dict[str, Any]:
    """
    What a node outputs, for the formulas of the nodes after it: the formula path
    to its data and its properties, keyed as the path expects.

    :param access: What the user may see of the node. When they may not see its
        table, the properties are left out and `table_accessible` is False. When
        they may not see a table of a node it reads, the properties built from
        its test run data are left out and `reads_hidden_data` is True.
    """

    service = node.service.specific
    path = formula_path(node)
    if not access.table_allows(service):
        return {"formula_path": path, "properties": {}, "table_accessible": False}
    schema = visible_schema(service, access) or {}
    if schema.get("type") == "array":
        schema = schema.get("items") or {}
    output = {"formula_path": path, "properties": _compact_properties(schema)}
    if not access.data_allows(service):
        output["reads_hidden_data"] = True
    return output


class NodeOutputs:
    """
    The output schema of a node of a workflow by its ID, or None when the
    workflow has no such node, reading each node once.
    """

    def __init__(self, user: AbstractUser, workflow: AutomationWorkflow):
        self.workflow = workflow
        self.access = AutomationNodeAccess(user)
        self._cache: dict[int, dict[str, Any] | None] = {}

    def __call__(self, node_id: int) -> dict[str, Any] | None:
        if node_id not in self._cache:
            node = AutomationNode.objects.filter(
                workflow=self.workflow, id=node_id
            ).first()
            if node is not None:
                self.access.add_nodes([node])
            self._cache[node_id] = (
                None if node is None else output_schema(node, self.access)
            )
        return self._cache[node_id]

    def any_hidden(self) -> bool:
        """Whether a node of the workflow shows data the user may not see."""

        return self.access.workflow_has_hidden_data(self.workflow)


def node_outputs(user: AbstractUser, workflow: AutomationWorkflow) -> NodeOutputs:
    """The output schemas of the nodes of a workflow, as the user may see them."""

    return NodeOutputs(user, workflow)


def describe_node(
    node: AutomationNode,
    previous: AutomationNode | None = None,
    output: str = "",
) -> dict[str, Any]:
    """A node as the node tools return it."""

    description: dict[str, Any] = {
        "id": node.id,
        "label": node.label,
        "type": node.get_type().type,
    }
    if previous is not None and output == CHILD_OUTPUT:
        description["parent_node_id"] = previous.id
    elif previous is not None:
        description["previous_node_ref"] = str(previous.id)
        if output:
            labels = {edge["uid"]: edge["label"] for edge in router_edges(previous)}
            description["router_edge_label"] = labels.get(output, "")
    edges = router_edges(node)
    if edges:
        # By label only: the tools name branches by label, and a client shown
        # the uid passes it as a node ref.
        description["edges"] = [{"label": edge["label"]} for edge in edges]
    return description


def describe_workflow_nodes(
    ctx: ToolContext, workflow_id: int, with_output_schema: bool = True
) -> list[dict[str, Any]]:
    """
    The nodes of a workflow of the context's workspace in execution order.

    :param with_output_schema: Whether to add each node's output schema, which
        reads the schema of every node's service.
    """

    workflow = get_workflow_in_workspace(ctx, workflow_id)
    # All the nodes, also those no path reaches, which nodes can still read.
    workflow_nodes = list(AutomationNodeService().get_nodes(ctx.user, workflow))
    ordered = nodes_in_order(ctx.user, workflow, workflow_nodes)
    access = (
        AutomationNodeAccess(ctx.user).add_nodes(workflow_nodes, all_of_workflow=True)
        if with_output_schema
        else None
    )
    nodes = []
    for node, previous, output in ordered:
        description = describe_node(node, previous, output)
        if with_output_schema:
            description["output_schema"] = output_schema(node, access)
        nodes.append(description)
    return nodes


@tool_execution
def list_nodes(
    ctx: ToolContext,
    workflow_id: Annotated[
        int, Field(description="The ID of the workflow to list nodes for.")
    ],
) -> dict[str, Any]:
    """
    List the nodes of a workflow in execution order, the trigger first. Each node
    has its id, label and type, the node it follows (previous_node_ref) and, on a
    router branch, the branch label. A node that runs inside a container node has
    the container's id as parent_node_id instead. A router lists its branches.
    output_schema
    says what a node outputs: a later node's formula reads a property with
    get('<formula_path>.<property key>'). A node with table_accessible false shows
    a table you can't access, so formulas can't read it.
    """

    return {"nodes": describe_workflow_nodes(ctx, workflow_id)}


# ---------------------------------------------------------------------------
# Writing nodes
# ---------------------------------------------------------------------------


def check_tables_in_workspace(ctx: ToolContext, table_ids: set[int]) -> None:
    """
    Check that the tables of row triggers and row actions are tables of the
    context's workspace the user can see.

    :raises Table.DoesNotExist: When one is not.
    """

    if not table_ids:
        return
    found = set(
        TableHandler()
        .list_workspace_tables(ctx.user, ctx.workspace)
        .filter(id__in=table_ids)
        .values_list("id", flat=True)
    )
    missing = sorted(table_ids - found)
    if missing:
        raise Table.DoesNotExist(f"Table {missing[0]} does not exist.")


def table_field_ids() -> Callable[[int], set[int]]:
    """Returns the ids of a table's fields, reading each table once."""

    cache: dict[int, set[int]] = {}

    def field_ids(table_id: int) -> set[int]:
        if table_id not in cache:
            cache[table_id] = set(
                DatabaseField.objects.filter(table_id=table_id).values_list(
                    "id", flat=True
                )
            )
        return cache[table_id]

    return field_ids


def node_refs(nodes: Iterable[AutomationNode]) -> NodeRefs:
    """The nodes of a workflow that a new node can follow, by their ID."""

    refs = NodeRefs()
    for node in nodes:
        edges = router_edges(node)
        refs.add(
            str(node.id),
            node.id,
            # The first branch wins when labels repeat, as in the editor's order.
            {edge["label"]: edge["uid"] for edge in reversed(edges)}
            if node.get_type().type == "router"
            else None,
        )
    return refs


def check_node_refs(refs: NodeRefs, nodes: list[ActionNodeCreate]) -> None:
    """
    Check that every node follows a known node, before anything is written.

    :raises DjangoValidationError: Naming the first unknown ref or branch.
    """

    existing = refs.ids()
    for node in nodes:
        if node.before_node_id is None:
            refs.resolve(node.previous_node_ref, node.router_edge_label)
        elif existing.get(str(node.before_node_id)) != node.before_node_id:
            raise DjangoValidationError(
                f"before_node_id {node.before_node_id} is not the ID of a node in "
                "the workflow."
            )
        if node.ref in refs:
            raise DjangoValidationError(
                f"ref '{node.ref}' is already the ref or ID of another node. Give "
                "each new node its own ref."
            )
        refs.add(node.ref, None, node.router_edges())


@dataclass
class NodeCreation:
    """The nodes a call created, and the values it could not set."""

    nodes: list[tuple[str, AutomationNode]] = field(default_factory=list)
    formula_errors: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "ref": ref,
                "id": node.id,
                "label": node.label,
                "type": node.get_type().type,
            }
            for ref, node in self.nodes
        ]

    def add_values(self, node: AutomationNode, values: ServiceValues) -> None:
        self.formula_errors.extend(
            formula_error(node, exc, **target) for exc, target in values.invalid
        )
        self.errors.extend(
            f"Node {node.id} ({node.label}): {error}" for error in values.errors
        )


def check_shifted_branch_chosen(
    spec: ActionNodeCreate,
    shifted: list[int],
    creation: NodeCreation,
) -> None:
    """
    Refuse to insert a router before existing nodes without being told which of
    its branches they move to: on the default branch they would run only when no
    branch matches, the opposite of what a caller adding a condition means.

    :param shifted: The IDs of the nodes the router is inserted before.
    :raises DjangoValidationError: When there are such nodes.
    """

    if shifted:
        # A node created earlier in the call is named by its ref: its ID goes
        # with the rollback.
        refs = {node.id: ref for ref, node in creation.nodes}
        names = ", ".join(f"'{refs.get(node_id, node_id)}'" for node_id in shifted)
        raise DjangoValidationError(
            f"Router '{spec.ref}' would be inserted before node {names}. Set its "
            "shifted_node_edge_label to the branch that node moves to: "
            f"{spec.branch_choices()}."
        )


def create_node(
    ctx: ToolContext,
    workflow: AutomationWorkflow,
    spec: TriggerNodeCreate | ActionNodeCreate,
    refs: NodeRefs,
    creation: NodeCreation,
    field_ids: Callable[[int], set[int]],
) -> AutomationNode:
    """
    Create a node after the node its definition names, and note it in ``refs`` so
    later nodes can follow it.
    """

    ctx.update_status(_("Creating node %(label)s...") % {"label": spec.label})
    values = ServiceValues(
        field_ids, refs=refs.ids(), outputs=node_outputs(ctx.user, workflow)
    )
    data: dict[str, Any] = {"label": spec.label}
    if isinstance(spec, TriggerNodeCreate):
        data["service"] = spec.to_orm_service_dict()
    else:
        graph = workflow.get_graph()
        if spec.before_node_id is not None:
            # In the place of that node, whatever was added before it since the
            # caller read the workflow.
            if graph.graph.get(graph.GRAPH_ROOT_KEY) == spec.before_node_id:
                raise DjangoValidationError(
                    f"before_node_id {spec.before_node_id} is the trigger: nothing "
                    "can run before it. Use previous_node_ref to add a node after "
                    "it."
                )
            data["reference_node_id"] = spec.before_node_id
            data["position"] = "north"
            data["output"] = ""
            shifted = [spec.before_node_id]
        else:
            data["reference_node_id"], data["output"] = refs.resolve(
                spec.previous_node_ref, spec.router_edge_label
            )
            shifted = graph.get_next_point_ids(
                data["reference_node_id"], data["output"]
            )
        next_output = spec.shifted_node_edge_uid()
        if next_output is None and spec.type == "router":
            check_shifted_branch_chosen(spec, shifted, creation)
        data["next_output"] = next_output or ""
        data["service"] = spec.to_orm_service_dict(values)
    node = CreateAutomationNodeActionType.do(
        ctx.user, automation_node_type_registry.get(spec.type), workflow, data
    )
    edges = spec.router_edges() if isinstance(spec, ActionNodeCreate) else None
    refs.add(spec.ref, node.id, edges)
    creation.nodes.append((spec.ref, node))
    creation.add_values(node, values)
    ctx.record_progress()
    return node


# The action nodes that act on a table.
ROW_ACTION_TYPES = {"create_row", "update_row", "delete_row"}


def node_table_ids(nodes: list[TriggerNodeCreate | ActionNodeCreate]) -> set[int]:
    """The tables the row triggers and row actions act on."""

    table_ids = set()
    for node in nodes:
        if isinstance(node, TriggerNodeCreate):
            table_id = node.table_id()
        else:
            # Another node's table_id is reported as unused, not looked up.
            table_id = node.table_id if node.type in ROW_ACTION_TYPES else None
        if table_id is not None:
            table_ids.add(table_id)
    return table_ids


def node_positions(
    ordered: list[tuple[AutomationNode, AutomationNode | None, str]],
) -> dict[int, tuple[int | None, str]]:
    """The node each node follows, and on which output, by node ID."""

    return {
        node.id: (previous.id if previous is not None else None, output)
        for node, previous, output in ordered
    }


def shifted_nodes(
    user: AbstractUser,
    workflow: AutomationWorkflow,
    existing: list[AutomationNode],
    positions: dict[int, tuple[int | None, str]],
    creation: NodeCreation,
) -> list[tuple[AutomationNode, AutomationNode | None, str]]:
    """
    The existing nodes that follow another node since the call, because a new
    node was inserted before them, with the node they follow and on which output.
    """

    created = [node for _ref, node in creation.nodes]
    ordered = nodes_in_order(user, workflow, existing + created)
    now = node_positions(ordered)
    return [
        (node, previous, output)
        for node, previous, output in ordered
        if node.id in positions and positions[node.id] != now[node.id]
    ]


@tool_execution
def add_nodes(
    ctx: ToolContext,
    workflow_id: Annotated[
        int, Field(description="The ID of the workflow to add nodes to.")
    ],
    nodes: Annotated[
        list[ActionNodeCreate],
        Field(
            description="The nodes to add, in order. previous_node_ref is the ID of "
            "a node of the workflow, as a string, or the ref of a node earlier in "
            "this list. before_node_id is the ID of a node of the workflow to "
            "insert the new node before."
        ),
    ],
) -> dict[str, Any]:
    """
    Add action and router nodes to a workflow, after existing nodes or after each
    other. Use list_nodes to find the IDs of the nodes to attach to, and
    router_edge_label to attach to a router branch. A new node is inserted right
    after the node it follows: the node that followed it there now follows the
    new node, still connected and with its settings, and is listed in
    shifted_nodes. To add a node before an existing one, set before_node_id to
    that node's ID: the new node takes its place, on the same branch or first in
    the same container, even when the workflow changed since list_nodes. Never
    delete and recreate a node to make room. A new router inserted before a node
    needs shifted_node_edge_label: the branch that node moves to, or 'default'.
    To add several nodes in a row, chain them by ref. A value that takes a
    formula is a formula when it looks like one (get(...), concat(...), ...),
    otherwise a literal; to store text that looks like a formula, send it as a
    quoted string such as 'Call now()'. A formula reads an
    earlier node with get('previous_node.<node id>...'), with a path list_nodes
    shows for that node, and a node defined earlier in the call can be named by
    its ref there.
    A valid formula is stored as written. An invalid one leaves that value empty
    and is returned in formula_errors with the reason: fix it with update_nodes.
    Nothing is written when a previous_node_ref, before_node_id or branch is
    unknown, before_node_id is the trigger, a ref is used twice, or a router
    inserted before a node has no shifted_node_edge_label.
    """

    if not nodes:
        raise DjangoValidationError("nodes must hold at least one node to add.")

    workflow = get_workflow_in_workspace(ctx, workflow_id)
    check_tables_in_workspace(ctx, node_table_ids(nodes))

    creation = NodeCreation()
    field_ids = table_field_ids()
    try:
        with transaction.atomic():
            # Read the nodes under the graph lock, so a concurrent change can't
            # make shifted_nodes report a node this call didn't move.
            AutomationNodeHandler().lock_graph(workflow)
            existing = list(AutomationNodeService().get_nodes(ctx.user, workflow))
            refs = node_refs(existing)
            check_node_refs(refs.copy(), nodes)
            positions = node_positions(nodes_in_order(ctx.user, workflow, existing))
            for node in nodes:
                create_node(ctx, workflow, node, refs, creation, field_ids)
            # In the transaction, so a failure here can't leave nodes the caller
            # doesn't know were created.
            shifted = shifted_nodes(ctx.user, workflow, existing, positions, creation)
    except Exception:
        # The cached graph still holds the inserts the rollback undid.
        AutomationNodeHandler().reload_graph(workflow)
        raise

    result: dict[str, Any] = {"created_nodes": creation.describe()}
    if shifted:
        result["shifted_nodes"] = [describe_node(*entry) for entry in shifted]
    if creation.errors:
        result["errors"] = creation.errors
    if creation.formula_errors:
        result["formula_errors"] = creation.formula_errors
    return result


def update_node(
    ctx: ToolContext,
    workflow: AutomationWorkflow,
    node_update: NodeUpdate,
    field_ids: Callable[[int], set[int]],
    as_formulas: bool = False,
    refs: dict[str, int] | None = None,
) -> tuple[AutomationNode, ServiceValues]:
    """
    Update a node of the workflow.

    :param as_formulas: Take every value as a formula, for a caller that wrote
        them as formulas.
    :param refs: The ID of nodes by the ref they were created under, for
        formulas that name them by ref.

    :returns: The node as it is now, the values that could not be set, and
        whether anything was written.
    :raises AutomationNodeDoesNotExist: When the node is not in the workflow.
    """

    try:
        node = get_node_in_workspace(ctx, node_update.node_id)
    except PermissionException:
        # Not found, like a missing node, so the result doesn't tell which.
        raise AutomationNodeDoesNotExist(node_update.node_id)
    if node.workflow_id != workflow.id:
        raise AutomationNodeDoesNotExist(node_update.node_id)
    if node_update.table_id is not None:
        check_tables_in_workspace(ctx, {node_update.table_id})

    values = ServiceValues(
        field_ids,
        as_formulas,
        refs=refs,
        updating=True,
        outputs=node_outputs(ctx.user, workflow),
    )
    data: dict[str, Any] = {}
    if node_update.label is not None:
        data["label"] = node_update.label
    service = node_update.to_update_service_dict(node, values)
    if service is not None:
        data["service"] = service
    if data:
        node = UpdateAutomationNodeActionType.do(ctx.user, node.id, data)
    return node, values, bool(data)


@tool_execution
def update_nodes(
    ctx: ToolContext,
    workflow_id: Annotated[
        int, Field(description="The ID of the workflow the nodes are in.")
    ],
    nodes: Annotated[
        list[NodeUpdate],
        Field(
            description="The node updates, each with a node_id and the values to change."
        ),
    ],
) -> dict[str, Any]:
    """
    Update nodes of a workflow: their label and settings, a row action's table
    and field values, and the conditions of a router's branches. A node's type and
    a trigger's settings cannot change. Give each node once, with all its changes.
    Values not given keep theirs. Formulas
    work as in add_nodes, except that a value with an invalid formula keeps what
    it had; the formula is returned in formula_errors. A node that fails is
    reported in errors and the others are still updated; updated_nodes lists the
    nodes that changed. If the user may not change a node, nothing is changed.
    """

    if not nodes:
        raise DjangoValidationError("nodes must hold at least one node update.")
    node_ids = [node_update.node_id for node_update in nodes]
    repeated = sorted({node_id for node_id in node_ids if node_ids.count(node_id) > 1})
    if repeated:
        # A formula error of the first update would be repaired after the second.
        raise DjangoValidationError(
            f"Node {', '.join(map(str, repeated))} is given more than once. Give "
            "each node one update with all its changes."
        )

    workflow = get_workflow_in_workspace(ctx, workflow_id)
    updated = []
    errors = []
    formula_errors = []
    field_ids = table_field_ids()

    with transaction.atomic():
        AutomationNodeHandler().lock_nodes(workflow, node_ids)
        for node_update in nodes:
            ctx.update_status(
                _("Updating node %(node_id)s...") % {"node_id": node_update.node_id}
            )
            try:
                # A savepoint, so a failed node leaves the transaction usable.
                with transaction.atomic():
                    node, values, changed = update_node(
                        ctx, workflow, node_update, field_ids
                    )
            except PermissionException:
                raise
            except Exception as exc:
                AutomationNodeHandler().reload_graph(workflow)
                errors.append(
                    f"Error updating node {node_update.node_id}: "
                    f"{item_error_message(exc)}"
                )
                continue
            if changed:
                updated.append({"node_id": node.id, "label": node.label})
            creation = NodeCreation()
            creation.add_values(node, values)
            errors.extend(creation.errors)
            formula_errors.extend(creation.formula_errors)

    result: dict[str, Any] = {"updated_nodes": updated}
    if errors:
        result["errors"] = errors
    if formula_errors:
        result["formula_errors"] = formula_errors
    return result


@tool_execution
def delete_nodes(
    ctx: ToolContext,
    node_ids: Annotated[
        list[int], Field(description="The IDs of the nodes to delete.")
    ],
) -> dict[str, Any]:
    """
    Move nodes to the trash, from where they can be restored. A router with nodes
    on its branches cannot be deleted. A node that fails is reported in errors and
    the others are still deleted.
    """

    if not node_ids:
        raise DjangoValidationError("node_ids must hold at least one node ID.")

    deleted = []
    errors = []

    with transaction.atomic():
        for node_id in node_ids:
            ctx.update_status(_("Deleting node %(node_id)s...") % {"node_id": node_id})
            try:
                # Not found whether the node is missing, elsewhere or hidden, so
                # the result doesn't tell which.
                try:
                    node = get_node_in_workspace(ctx, node_id)
                except PermissionException:
                    raise AutomationNodeDoesNotExist(node_id)
                try:
                    with transaction.atomic():
                        DeleteAutomationNodeActionType.do(ctx.user, node_id)
                except Exception:
                    AutomationNodeHandler().reload_graph(node.workflow)
                    raise
            except PermissionException:
                errors.append(
                    f"Permission denied for node {node_id}; it was not deleted."
                )
                continue
            except Exception as exc:
                errors.append(
                    f"Error deleting node {node_id}: {item_error_message(exc)}"
                )
                continue
            deleted.append(node_id)

    result: dict[str, Any] = {"deleted_node_ids": deleted}
    if errors:
        result["errors"] = errors
    return result
