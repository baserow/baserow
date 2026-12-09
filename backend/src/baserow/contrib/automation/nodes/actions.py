from dataclasses import dataclass, field
from typing import Any

from django.contrib.auth.models import AbstractUser
from django.utils.translation import gettext_lazy as _

from baserow.contrib.automation.action_scopes import (
    NODE_ACTION_CONTEXT,
    WorkflowActionScopeType,
)
from baserow.contrib.automation.nodes.exceptions import AutomationNodeNotDeletable
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.models import (
    AutomationActionNode,
    AutomationNode,
    CoreRouterActionNode,
)
from baserow.contrib.automation.nodes.node_types import AutomationNodeType
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.nodes.service import AutomationNodeService
from baserow.contrib.automation.nodes.trash_types import AutomationNodeTrashableItemType
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.integrations.core.models import CoreRouterServiceEdge
from baserow.core.action.models import Action
from baserow.core.action.registries import ActionTypeDescription, UndoableActionType
from baserow.core.graph.types import GraphPointPositionType
from baserow.core.trash.handler import TrashHandler


class CreateAutomationNodeActionType(UndoableActionType):
    type = "create_automation_node"
    analytics_params = ["automation_id", "workflow_id", "node_id", "node_type"]
    description = ActionTypeDescription(
        _("Create automation node"),
        _("Node (%(node_id)s) created"),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        node_id: int
        node_type: str
        # The output of the node that the nodes it was inserted before follow.
        next_output: str = ""
        # The nodes that moved onto next_output, the children of containers
        # among them included, so undo can tell a node another session added
        # there since.
        moved_node_ids: list[int] = field(default_factory=list)
        # Optional, so that the actions stored before it was added still load.
        workflow_id: int | None = None

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        node_type: AutomationNodeType,
        workflow: AutomationWorkflow,
        data: dict,
    ) -> AutomationNode:
        node = AutomationNodeService().create_node(user, node_type, workflow, **data)
        next_output = data.get("next_output", "")
        moved_ids = (
            list(
                node.workflow.get_graph().get_branch_layout(node, next_output)["points"]
            )
            if next_output
            else []
        )

        cls.register_action(
            user=user,
            params=cls.Params(
                node.workflow.automation.id,
                node.workflow.automation.name,
                node.id,
                node.get_type().type,
                # Only when nodes moved there, so undo and redo don't move nodes
                # added on that output later.
                next_output if moved_ids else "",
                moved_node_ids=[int(node_id) for node_id in moved_ids],
                workflow_id=node.workflow_id,
            ),
            scope=cls.scope(node.workflow.id),
            workspace=node.workflow.automation.workspace,
        )
        return node

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        if params.next_output:
            # Back on the default output, the nodes take the node's place when it
            # is deleted, as before it was inserted. Nodes added to the default
            # output since follow them.
            node = AutomationNodeHandler().get_node(params.node_id)
            # Read the graph under the lock, so the check and the join see the
            # same graph.
            AutomationNodeHandler().lock_graph(node.workflow)
            graph = node.workflow.get_graph()
            cls._check_branch_holds_only_moved_nodes(node, params)
            branch_ids = graph.get_chain_ids(node, params.next_output)
            if graph.get_chain_ids(node, ""):
                cls._check_chain_can_be_followed(node, params.next_output)
            graph.join_next_points(node, params.next_output, "")
            run_layout = graph.get_run_layout(node, "", branch_ids)
        AutomationNodeService().delete_node(user, params.node_id)
        if params.next_output:
            # Redo and a restore from the trash both split the chain again, where
            # the nodes on the branch end.
            AutomationNodeTrashableItemType.split_outputs_on_restore(
                params.node_id,
                params.next_output,
                [int(node_id) for node_id in branch_ids],
                run_layout,
            )

    @classmethod
    def _check_branch_holds_only_moved_nodes(cls, node: AutomationNode, params: Params):
        """
        Check the branch on next_output, the children of containers on it
        included, holds only nodes the insert moved there. Another node there,
        added or put in place of a moved one by another session, runs only when
        the branch matches, and would run every time once the node is removed.

        :raises AutomationNodeNotDeletable: When the branch, or a container on it,
            holds another node.
        """

        others = [
            node_id
            for node_id in node.workflow.get_graph().get_branch_layout(
                node, params.next_output
            )["points"]
            if int(node_id) not in params.moved_node_ids
        ]
        if others:
            raise AutomationNodeNotDeletable(
                f"Node {node.id} can't be removed: node {others[0]} on its branch "
                "wasn't moved there by this step, and would then run every time. "
                f"This step can't be undone: to remove node {node.id}, move the "
                "nodes off its outputs, then delete it."
            )

    @classmethod
    def _check_chain_can_be_followed(cls, node: AutomationNode, output: str):
        """
        Check the nodes on the default output of a node can follow the chain on
        another of its outputs. A chain that holds a router with branches can't be
        followed: the chain goes on along its default branch, so they would run
        only when none of its branches match.

        :raises AutomationNodeNotDeletable: When the chain holds such a router.
        """

        chain_ids = [
            int(node_id)
            for node_id in node.workflow.get_graph().get_chain_ids(node, output)
        ]
        # Only a router has outputs besides the default one, one per branch. With
        # no branch, its default output always runs. Read in one query, as the
        # graph is locked.
        routers = set(
            CoreRouterActionNode.objects.filter(
                id__in=chain_ids,
                service_id__in=CoreRouterServiceEdge.objects.values("service_id"),
            ).values_list("id", flat=True)
        )
        router_id = next((id_ for id_ in chain_ids if id_ in routers), None)
        if router_id is not None:
            raise AutomationNodeNotDeletable(
                f"Node {node.id} can't be removed: the nodes on its default "
                f"output would follow router {router_id} and run only when "
                "none of its branches match. This step can't be undone: to "
                f"remove node {node.id}, move the nodes off its outputs, then "
                "delete it."
            )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        TrashHandler.restore_item(
            user,
            AutomationNodeTrashableItemType.type,
            params.node_id,
        )


class UpdateAutomationNodeActionType(UndoableActionType):
    type = "update_automation_node"
    # Sent for every change made in the node's side panel, which would drown the
    # other automation events.
    capture_analytics_event = False
    description = ActionTypeDescription(
        _("Update automation node"),
        _("Node (%(node_id)s) updated"),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        node_id: int
        node_type: str
        node_original_params: dict[str, Any]
        node_new_params: dict[str, Any]

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        node_id: int,
        new_data: dict,
    ) -> AutomationNode:
        updated_node = AutomationNodeService().update_node(user, node_id, **new_data)

        cls.register_action(
            user=user,
            params=cls.Params(
                updated_node.node.workflow.automation.id,
                updated_node.node.workflow.automation.name,
                updated_node.node.id,
                updated_node.node.get_type().type,
                updated_node.original_values,
                updated_node.new_values,
            ),
            scope=cls.scope(updated_node.node.workflow.id),
            workspace=updated_node.node.workflow.automation.workspace,
        )

        return updated_node.node

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        AutomationNodeService().update_node(
            user, params.node_id, **params.node_original_params
        )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        AutomationNodeService().update_node(
            user, params.node_id, **params.node_new_params
        )


class DeleteAutomationNodeActionType(UndoableActionType):
    type = "delete_automation_node"
    analytics_params = ["automation_id", "workflow_id", "node_id", "node_type"]
    description = ActionTypeDescription(
        _("Delete automation node"),
        _("Node (%(node_id)s) deleted"),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        node_id: int
        node_type: str
        # Optional, so that the actions stored before it was added still load.
        workflow_id: int | None = None

    @classmethod
    def do(cls, user: AbstractUser, node_id: int) -> None:
        node = AutomationNodeService().delete_node(user, node_id)
        automation = node.workflow.automation
        cls.register_action(
            user=user,
            params=cls.Params(
                automation.id,
                automation.name,
                node_id,
                node.get_type().type,
                workflow_id=node.workflow_id,
            ),
            scope=cls.scope(node.workflow.id),
            workspace=automation.workspace,
        )

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        TrashHandler.restore_item(
            user,
            AutomationNodeTrashableItemType.type,
            params.node_id,
        )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        AutomationNodeService().delete_node(user, params.node_id)


class DuplicateAutomationNodeActionType(UndoableActionType):
    type = "duplicate_automation_node"
    analytics_params = ["automation_id", "workflow_id", "node_id", "node_type"]
    description = ActionTypeDescription(
        _("Duplicate automation node"),
        _("Node (%(node_id)s) duplicated"),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        workflow_id: int
        node_id: int  # The source node id
        node_type: str  # The source node type
        duplicated_node_id: int

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        source_node_id: int,
    ) -> AutomationNode:
        source_node = AutomationNodeService().get_node(user, source_node_id)
        duplicated_node = AutomationNodeService().duplicate_node(user, source_node_id)
        workflow = source_node.workflow
        cls.register_action(
            user=user,
            params=cls.Params(
                workflow.automation_id,
                workflow.automation.name,
                workflow.id,
                source_node_id,
                source_node.get_type().type,
                duplicated_node.id,
            ),
            scope=cls.scope(workflow.id),
            workspace=workflow.automation.workspace,
        )
        return duplicated_node

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        # Trash the duplicated node.
        AutomationNodeService().delete_node(
            user, params.duplicated_node_id, ignore_user_for_signal=True
        )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        # Restore the duplicated node again.
        TrashHandler.restore_item(
            user,
            AutomationNodeTrashableItemType.type,
            params.duplicated_node_id,
        )


class ReplaceAutomationNodeActionType(UndoableActionType):
    type = "replace_automation_node"
    # `node_type` is the type the node was replaced with.
    analytics_params = [
        "automation_id",
        "workflow_id",
        "node_id",
        "node_type",
        "original_node_type",
    ]
    description = ActionTypeDescription(
        _("Replace automation node"),
        _(
            "Node (%(node_id)s) changed from a type "
            "of %(original_node_type)s to %(node_type)s"
        ),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        workflow_id: int
        node_id: int
        node_type: str
        original_node_id: int
        original_node_type: str

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        node_id: int,
        new_node_type: str,
    ) -> AutomationNode:
        replacement = AutomationNodeService().replace_node(user, node_id, new_node_type)
        replaced_node = replacement.node

        cls.register_action(
            user=user,
            params=cls.Params(
                replaced_node.workflow.automation.id,
                replaced_node.workflow.automation.name,
                replaced_node.workflow_id,
                replaced_node.id,
                replaced_node.get_type().type,
                replacement.original_node_id,
                replacement.original_node_type,
            ),
            scope=cls.scope(replaced_node.workflow.id),
            workspace=replaced_node.workflow.automation.workspace,
        )
        return replaced_node

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        # Restore the node to its original type.
        restored_node = TrashHandler.restore_item(
            user,
            AutomationNodeTrashableItemType.type,
            params.original_node_id,
        )

        AutomationNodeService().replace_node(
            user, params.node_id, params.original_node_type, existing_node=restored_node
        )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        # Restore the node to its new type again.
        restored_node = TrashHandler.restore_item(
            user,
            AutomationNodeTrashableItemType.type,
            params.node_id,
        )

        AutomationNodeService().replace_node(
            user, params.original_node_id, params.node_type, existing_node=restored_node
        )


class MoveAutomationNodeActionType(UndoableActionType):
    type = "move_automation_node"
    analytics_params = ["automation_id", "workflow_id", "node_id", "node_type"]
    description = ActionTypeDescription(
        _("Moved automation node"),
        _("Node (%(node_id)s) moved"),
        NODE_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        automation_id: int
        automation_name: str
        workflow_id: int
        node_id: int
        node_type: str
        origin_reference_node_id: int
        origin_position: GraphPointPositionType
        origin_output: str
        destination_reference_node_id: int
        destination_position: GraphPointPositionType
        destination_output: str
        # Reversible modifications node types made to reconcile the workflow
        # after the move, keyed by node type. Reverted on undo.
        move_extra_data: dict = field(default_factory=dict)

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        node_id: int,
        reference_node_id: int | None,
        position: GraphPointPositionType,
        output: str,
    ) -> AutomationActionNode:
        move = AutomationNodeService().move_node(
            user,
            node_id,
            reference_node_id,
            position,
            output,
        )
        node = move.node
        workflow = node.workflow
        cls.register_action(
            user=user,
            params=cls.Params(
                workflow.automation_id,
                workflow.automation.name,
                workflow.id,
                node.id,
                node.get_type().type,
                move.previous_reference_node.id,
                move.previous_position,
                move.previous_output,
                reference_node_id,
                position,
                output,
                move.move_extra_data,
            ),
            scope=cls.scope(workflow.id),
            workspace=workflow.automation.workspace,
        )
        return node

    @classmethod
    def scope(cls, workflow_id):
        return WorkflowActionScopeType.value(workflow_id)

    @classmethod
    def undo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_undo: Action,
    ):
        AutomationNodeService().move_node(
            user,
            params.node_id,
            params.origin_reference_node_id,
            params.origin_position,
            params.origin_output,
        )
        # The node is back at its original level, so revert the reconciliations
        # the move made (e.g. restore Go to links it cleared).
        for node_type_str, modifications in params.move_extra_data.items():
            automation_node_type_registry.get(node_type_str).revert_move(
                user, modifications
            )

    @classmethod
    def redo(
        cls,
        user: AbstractUser,
        params: Params,
        action_to_redo: Action,
    ):
        AutomationNodeService().move_node(
            user,
            params.node_id,
            params.destination_reference_node_id,
            params.destination_position,
            params.destination_output,
        )
