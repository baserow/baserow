import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from django.contrib.auth.models import AbstractUser
from django.db import IntegrityError, router, transaction
from django.db.models import Count, Prefetch, QuerySet
from django.utils import timezone

from baserow.contrib.automation.history.constants import (
    HISTORY_CLEANUP_BATCH_SIZE,
    HISTORY_CLEANUP_NODE_HISTORY_BATCH_SIZE,
    HistoryStatusChoices,
)
from baserow.contrib.automation.history.exceptions import (
    AutomationNodeHistoryDoesNotExist,
    AutomationWorkflowHistoryCancellationAlreadyRequested,
    AutomationWorkflowHistoryDoesNotExist,
    AutomationWorkflowHistoryNodeResultDoesNotExist,
    AutomationWorkflowHistoryNotRunning,
)
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationNodeResult,
    AutomationWorkflowHistory,
    AutomationWorkflowHistoryResponse,
)
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.signals import automation_node_dispatch_cancelled
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.automation.workflows.signals import (
    automation_workflow_run_finished,
)
from baserow.contrib.integrations.core.constants import RESPONSE_BODY_TYPE
from baserow.core.db import specific_iterator
from baserow.core.registries import subject_type_registry
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.models import Service
from baserow.core.types import Subject
from baserow.core.user.identity import get_user_type


class AutomationHistoryHandler:
    RESPONSE_POLL_INITIAL_INTERVAL_SECONDS = 0.1
    RESPONSE_POLL_MAX_INTERVAL_SECONDS = 1.0
    RESPONSE_POLL_BACKOFF_MULTIPLIER = 2

    def get_workflow_histories(
        self, workflow: AutomationWorkflow, base_queryset: Optional[QuerySet] = None
    ) -> QuerySet[AutomationWorkflowHistory]:
        """
        Returns all the AutomationWorkflowHistory related to the provided workflow.

        Excludes any simulation histories that haven't yet been deleted.
        """

        if base_queryset is None:
            base_queryset = AutomationWorkflowHistory.objects.all()

        return base_queryset.filter(
            original_workflow=workflow,
            simulate_until_node__isnull=True,
        )

    def get_workflow_history(
        self, history_id: int, base_queryset: Optional[QuerySet] = None
    ) -> AutomationWorkflowHistory:
        """
        Returns a AutomationWorkflowHistory by its ID.

        :param history_id: The ID of the AutomationWorkflowHistory.
        :param base_queryset: Can be provided to already filter or apply performance
            improvements to the queryset when it's being executed.
        :raises AutomationWorkflowHistoryDoesNotExist: If the history doesn't exist.
        :return: The model instance of the AutomationWorkflowHistory
        """

        if base_queryset is None:
            base_queryset = AutomationWorkflowHistory.objects.all()

        try:
            return base_queryset.select_related(
                "workflow__automation__workspace", "cancellation_requested_by"
            ).get(id=history_id)
        except AutomationWorkflowHistory.DoesNotExist:
            raise AutomationWorkflowHistoryDoesNotExist(history_id)

    def create_workflow_history(
        self,
        original_workflow: AutomationWorkflow,
        workflow: AutomationWorkflow,
        started_on: datetime,
        is_test_run: bool,
        event_payload: Optional[Union[Dict, List[Dict]]] = None,
        simulate_until_node: Optional[AutomationNode] = None,
        status: HistoryStatusChoices = HistoryStatusChoices.STARTED,
        completed_on: Optional[datetime] = None,
        message: str = "",
        triggered_by: Optional[Subject] = None,
    ) -> AutomationWorkflowHistory:
        """
        Creates a history entry for a Workflow run.

        :param triggered_by: The subject who deliberately started the run, when
            one did. An event-started run has none.
        """

        triggered_by_values = {}
        if triggered_by is not None:
            subject_type = subject_type_registry.get_by_model(triggered_by)
            triggered_by_values = {
                "triggered_by_id": triggered_by.id,
                "triggered_by_type": subject_type.type,
                "triggered_by_user_type": get_user_type(triggered_by),
                "triggered_by_name": subject_type.get_display_name(triggered_by),
            }

        return AutomationWorkflowHistory.objects.create(
            workflow=workflow,
            original_workflow=original_workflow,
            started_on=started_on,
            is_test_run=is_test_run,
            simulate_until_node=simulate_until_node,
            event_payload=event_payload,
            status=status,
            completed_on=completed_on,
            message=message,
            **triggered_by_values,
        )

    def delete_workflow_histories(self, workflow_history_ids: List[int]) -> int:
        """
        Deletes the given runs with everything that hangs off them (node
        histories, node results and responses) in one transaction, without
        loading any row.

        Django's delete collector is not used because it would load every run
        and every node history before deleting them, 100 node histories per
        query. This must therefore be updated when a model gains a relation to
        one of these models.

        :param workflow_history_ids: The ids of the runs to delete.
        :return: The number of runs deleted.
        """

        if not workflow_history_ids:
            return 0

        with transaction.atomic():
            AutomationNodeResult.objects.filter(
                node_history__workflow_history_id__in=workflow_history_ids
            )._raw_delete(using=router.db_for_write(AutomationNodeResult))
            AutomationNodeHistory.objects.filter(
                workflow_history_id__in=workflow_history_ids
            )._raw_delete(using=router.db_for_write(AutomationNodeHistory))
            AutomationWorkflowHistoryResponse.objects.filter(
                workflow_history_id__in=workflow_history_ids
            )._raw_delete(using=router.db_for_write(AutomationWorkflowHistoryResponse))
            return AutomationWorkflowHistory.objects.filter(
                id__in=workflow_history_ids
            )._raw_delete(using=router.db_for_write(AutomationWorkflowHistory))

    def _delete_node_histories_in_batches(
        self,
        workflow_history_ids: List[int],
        batch_size: int,
        deadline: Optional[float] = None,
    ) -> bool:
        """
        Deletes the node histories of the given runs with their node results,
        `batch_size` at a time and each batch committed on its own, until fewer
        than `batch_size` are left. A run has one node history per node and per
        iteration, so without this the time to delete a batch of runs would have
        no limit.

        The node histories that are left are deleted together with the runs, so
        that runs with few node histories are deleted in one transaction.

        :param workflow_history_ids: The ids of the runs.
        :param batch_size: The maximum number of node histories to delete per
            transaction.
        :param deadline: The `time.monotonic()` value after which no new batch is
            started. `None` means no limit.
        :return: Whether it stopped on the deadline, in which case the runs may
            have `batch_size` node histories or more left.
        """

        while True:
            # Not ordered, so that the index on the run is enough to find them.
            node_history_ids = list(
                AutomationNodeHistory.objects.filter(
                    workflow_history_id__in=workflow_history_ids
                )
                .order_by()
                .values_list("id", flat=True)[:batch_size]
            )
            if len(node_history_ids) < batch_size:
                return False
            with transaction.atomic():
                AutomationNodeResult.objects.filter(
                    node_history_id__in=node_history_ids
                )._raw_delete(using=router.db_for_write(AutomationNodeResult))
                AutomationNodeHistory.objects.filter(
                    id__in=node_history_ids
                )._raw_delete(using=router.db_for_write(AutomationNodeHistory))
            if deadline is not None and time.monotonic() >= deadline:
                return True

    def _delete_entries_in_batches(
        self,
        queryset: QuerySet,
        batch_size: int,
        deadline: Optional[float] = None,
        node_history_batch_size: int = HISTORY_CLEANUP_NODE_HISTORY_BATCH_SIZE,
    ) -> Tuple[int, bool]:
        """
        Deletes the runs of the queryset `batch_size` at a time. Each batch is
        committed on its own, so the batches already deleted stay deleted if the
        process is stopped halfway. So are the node histories of a batch that has
        `node_history_batch_size` of them or more: they are deleted before its
        runs, in transactions of their own.

        :param queryset: The runs to delete.
        :param batch_size: The maximum number of runs to delete per transaction.
        :param deadline: The `time.monotonic()` value after which no new batch is
            started. `None` means no limit.
        :param node_history_batch_size: The maximum number of node histories to
            delete per transaction.
        :return: The number of runs deleted, and whether it stopped on the
            deadline. It may then have left runs: it doesn't look whether the
            batch it stopped after was the last one.
        """

        deleted, last_id = 0, 0
        while True:
            # The `id__gt` keeps a batch from walking again past what earlier
            # batches left behind.
            ids = list(
                queryset.filter(id__gt=last_id)
                .order_by("id")
                .values_list("id", flat=True)[:batch_size]
            )
            if self._delete_node_histories_in_batches(
                ids, node_history_batch_size, deadline
            ):
                # The runs of this batch are kept until all but a few of their
                # node histories are gone. The next call selects them again.
                return deleted, True
            deleted += self.delete_workflow_histories(ids)
            if len(ids) < batch_size:
                return deleted, False
            last_id = ids[-1]
            # `>=` so that a limit of 0 stops after the first batch, even when the
            # clock doesn't move.
            if deadline is not None and time.monotonic() >= deadline:
                return deleted, True

    def delete_entries_older_than(
        self,
        cutoff: datetime,
        batch_size: int = HISTORY_CLEANUP_BATCH_SIZE,
        time_limit: Optional[float] = None,
        node_history_batch_size: int = HISTORY_CLEANUP_NODE_HISTORY_BATCH_SIZE,
    ) -> Tuple[int, bool]:
        """
        Deletes all the runs that started before the given cutoff, with their
        node histories, node results and responses. Runs that are still
        `started` are never deleted.

        :param cutoff: The date and time before which all runs will be deleted.
        :param batch_size: The maximum number of runs to delete per transaction.
        :param time_limit: The seconds after which no new batch is started.
        :param node_history_batch_size: The maximum number of node histories to
            delete per transaction.
        :return: The number of runs deleted, and whether it stopped on the time
            limit, in which case it may have left runs to delete for a next call.
        """

        deadline = None if time_limit is None else time.monotonic() + time_limit
        return self._delete_entries_in_batches(
            AutomationWorkflowHistory.objects.exclude(
                status=HistoryStatusChoices.STARTED
            ).filter(started_on__lt=cutoff),
            batch_size,
            deadline,
            node_history_batch_size,
        )

    def delete_entries_over_max_count(
        self,
        max_entries: int,
        cutoff: datetime,
        batch_size: int = HISTORY_CLEANUP_BATCH_SIZE,
        time_limit: Optional[float] = None,
        node_history_batch_size: int = HISTORY_CLEANUP_NODE_HISTORY_BATCH_SIZE,
    ) -> Tuple[int, bool]:
        """
        Deletes, for every workflow, the runs beyond its `max_entries` newest runs
        that started before the given cutoff, with their node histories, node
        results and responses. Runs that are still `started` are never deleted.

        Runs started after the cutoff are always kept whatever their number, so
        that recent history is available for investigation even when a workflow
        runs excessively (e.g. in a tight loop).

        The `max_entries`-th newest run of each workflow is looked up once per
        workflow instead of with a correlated subquery, because such a subquery
        is evaluated again for every candidate row.

        :param max_entries: The number of newest runs to keep per workflow.
        :param cutoff: The date and time after which runs are always kept.
        :param batch_size: The maximum number of runs to delete per transaction.
        :param time_limit: The seconds after which no new batch is started,
            counted from when the workflows over the limit are known.
        :param node_history_batch_size: The maximum number of node histories to
            delete per transaction.
        :return: The number of runs deleted, and whether it stopped on the time
            limit, in which case it may have left runs to delete for a next call.
        """

        workflow_ids = list(
            AutomationWorkflowHistory.objects.order_by()
            .values("original_workflow_id")
            .annotate(run_count=Count("id"))
            .filter(run_count__gt=max_entries)
            .order_by("original_workflow_id")
            .values_list("original_workflow_id", flat=True)
        )
        # Taken after the candidates are loaded so that finding them doesn't eat
        # into the time to delete.
        deadline = None if time_limit is None else time.monotonic() + time_limit

        deleted = 0
        for index, workflow_id in enumerate(workflow_ids):
            newest = list(
                AutomationWorkflowHistory.objects.filter(
                    original_workflow_id=workflow_id
                )
                .order_by("-started_on")
                .values_list("started_on", flat=True)[max_entries - 1 : max_entries]
            )
            if not newest:
                # The workflow lost runs since the candidates were loaded.
                continue

            workflow_deleted, stopped = self._delete_entries_in_batches(
                AutomationWorkflowHistory.objects.exclude(
                    status=HistoryStatusChoices.STARTED
                ).filter(
                    original_workflow_id=workflow_id,
                    started_on__lt=min(newest[0], cutoff),
                ),
                batch_size,
                deadline,
                node_history_batch_size,
            )
            deleted += workflow_deleted
            if stopped:
                return deleted, True
            # Only a workflow that deleted runs can end the pass, so that the
            # workflows with nothing eligible never keep the rule from deleting at
            # least one batch.
            if (
                workflow_deleted
                and deadline is not None
                and time.monotonic() >= deadline
                and index < len(workflow_ids) - 1
            ):
                return deleted, True
        return deleted, False

    def request_workflow_history_cancellation(
        self, workflow_history: AutomationWorkflowHistory, user: AbstractUser
    ) -> AutomationWorkflowHistory:
        """
        Records that `user` asked for the given run to be cancelled.

        This is the first phase of a cooperative cancellation: a node that is
        being dispatched is not interrupted. The runner reads the request fields
        before dispatching every node and finalizes the run itself, see
        `finalize_workflow_history_cancellation`. Nodes that are only waiting to
        be resumed are stopped right away, see `cancel_waiting_nodes`.

        The update is conditional so that it never clobbers a run that has just
        reached a terminal status, and so that only the first request is recorded:
        a later one is refused and keeps the attribution of the first requester,
        which tells that later requester somebody else asked before them.

        :param workflow_history: The run to cancel.
        :param user: The user requesting the cancellation.
        :raises AutomationWorkflowHistoryNotRunning: If the run already resolved.
        :raises AutomationWorkflowHistoryCancellationAlreadyRequested: If the
            cancellation of the run was already requested.
        :return: The refreshed workflow history.
        """

        updated = AutomationWorkflowHistory.objects.filter(
            id=workflow_history.id,
            status=HistoryStatusChoices.STARTED,
            cancellation_requested_on__isnull=True,
        ).update(
            cancellation_requested_by=user,
            cancellation_requested_on=timezone.now(),
        )

        # Whether we won the update or not, the row decides the outcome: a run that
        # already resolved is an error even if our request landed first. A run that
        # is still running but wasn't updated was already flagged by someone else.
        workflow_history = self.get_workflow_history(workflow_history.id)
        if workflow_history.status != HistoryStatusChoices.STARTED:
            raise AutomationWorkflowHistoryNotRunning(workflow_history.id)
        if not updated:
            raise AutomationWorkflowHistoryCancellationAlreadyRequested(
                workflow_history.id
            )

        if self.cancel_waiting_nodes(workflow_history):
            # The run was stopped right away, so the requester gets the
            # cancelled row rather than the `started` one read above.
            workflow_history = self.get_workflow_history(workflow_history.id)

        return workflow_history

    def cancel_waiting_nodes(self, workflow_history: AutomationWorkflowHistory) -> bool:
        """
        Stops the nodes of a run that are waiting to be resumed later, e.g. a
        "Wait" node, right after the cancellation of that run was requested.

        A waiting node holds no worker, so nothing of the run is running that
        could notice the request: without this, the run would stay `started`
        until the node's resume task wakes up, which is up to one countdown
        chunk later. Every row is stopped with a conditional update from
        `waiting`, the same race rule as the resume claim, so a node that a
        resume task just claimed is left to the runner, which notices the
        request before it dispatches the next node.

        The run itself is finalized only once no node of it is left running or
        waiting: a branch that is mid-dispatch finalizes the run itself, and so
        does the resume task of a node that just lost its row to a claim.

        :param workflow_history: The run whose cancellation was requested.
        :return: True if this call finalized the run as cancelled.
        """

        message = self._cancellation_message(workflow_history)
        now = timezone.now()
        waiting_node_histories = AutomationNodeHistory.objects.filter(
            workflow_history=workflow_history,
            status=HistoryStatusChoices.WAITING,
        ).select_related("node")

        stopped_any = False
        for node_history in waiting_node_histories:
            stopped = AutomationNodeHistory.objects.filter(
                id=node_history.id, status=HistoryStatusChoices.WAITING
            ).update(
                status=HistoryStatusChoices.CANCELLED,
                message=message,
                completed_on=now,
            )
            if not stopped:
                continue

            stopped_any = True
            node_history.status = HistoryStatusChoices.CANCELLED
            node_history.message = message
            node_history.completed_on = now
            # Saves the receivers a query: the rows were read for this run.
            node_history.workflow_history = workflow_history
            automation_node_dispatch_cancelled.send(
                self, node=node_history.node, node_history=node_history
            )

        if not stopped_any:
            return False

        if AutomationNodeHistory.objects.filter(
            workflow_history=workflow_history,
            status__in=(HistoryStatusChoices.STARTED, HistoryStatusChoices.WAITING),
        ).exists():
            return False

        return self.finalize_workflow_history_cancellation(workflow_history)

    def _cancellation_message(self, workflow_history: AutomationWorkflowHistory) -> str:
        """What a cancelled run and the nodes it stopped say."""

        # requester can be None if the user's account was deleted.
        requester = workflow_history.cancellation_requested_by
        if requester is not None:
            return f"Cancelled by {requester.first_name} ({requester.id})."
        return "Cancelled."

    def finalize_workflow_history_cancellation(
        self, workflow_history: AutomationWorkflowHistory
    ) -> bool:
        """
        Marks a run whose cancellation was requested as `CANCELLED`.

        Called by the runner when it notices the cancellation request before
        dispatching a node. The update is guarded on the run still being `STARTED`
        so that it is idempotent: it never overwrites a run that was resolved in
        the meantime (e.g. by the timeout sweep or the dispatch-done handler), and
        it stays safe if dispatches within a run ever execute concurrently.

        :param workflow_history: The run to finalize.
        :return: True if this call performed the finalization.
        """

        message = self._cancellation_message(workflow_history)

        now = timezone.now()
        updated = AutomationWorkflowHistory.objects.filter(
            id=workflow_history.id,
            status=HistoryStatusChoices.STARTED,
        ).update(
            status=HistoryStatusChoices.CANCELLED,
            completed_on=now,
            message=message,
        )
        if updated != 1:
            return False

        workflow_history.status = HistoryStatusChoices.CANCELLED
        workflow_history.completed_on = now
        workflow_history.message = message
        self.notify_run_finished(workflow_history)
        return True

    def notify_run_finished(self, workflow_history: AutomationWorkflowHistory) -> None:
        """
        Sends `automation_workflow_run_finished` for a run that just ended, once
        the transaction that ended it commits, so a transaction retried after a
        deadlock doesn't count it twice. Call it only where the run went from
        `started` to its final status, so that every run is counted once.

        :param workflow_history: The run, with its final status and
            `completed_on`. Simulations are ignored.
        """

        if workflow_history.simulate_until_node_id is not None:
            return

        from baserow.contrib.automation.workflows.analytics import RunSummary

        transaction.on_commit(
            lambda: automation_workflow_run_finished.send_robust(
                self,
                workflow_history=workflow_history,
                summary=RunSummary(workflow_history),
            )
        )

    def create_node_history(
        self,
        workflow_history: AutomationWorkflowHistory,
        node: AutomationNode,
        started_on: datetime,
        status: HistoryStatusChoices = HistoryStatusChoices.STARTED,
        completed_on: Optional[datetime] = None,
        message: str = "",
        attempt: int = 1,
        iteration_path: str = "",
        read_table_ids: Optional[List[int]] = None,
    ) -> AutomationNodeHistory:
        """
        Creates a history entry for a Node dispatch. Every attempt of a node
        gets its own entry; `attempt` records which one this is, starting at 1.
        `iteration_path` is the iteration the node is dispatched in ("" outside
        an iterator). `read_table_ids` are the tables the dispatch reads, which
        decide who may later see its message and result.
        """

        return AutomationNodeHistory.objects.create(
            workflow_history=workflow_history,
            node=node,
            started_on=started_on,
            status=status,
            completed_on=completed_on,
            message=message,
            attempt=attempt,
            iteration_path=iteration_path,
            read_table_ids=read_table_ids,
        )

    def create_node_result(
        self,
        node_history: AutomationNodeHistory,
        result: Optional[Union[Dict, List[Dict]]] = None,
        iteration_path: str = "",
    ) -> AutomationNodeResult:
        """Saves the result of a Node dispatch."""

        result = result if result else {}
        return AutomationNodeResult.objects.create(
            node_history=node_history,
            iteration_path=iteration_path,
            result=result,
        )

    def get_node_result(self, history, node, iteration_path):
        """
        Returns the result for the given history/node/iteration_path.

        A node can be dispatched several times within a single run when a jump
        (e.g. the "Go to node" node) loops execution back to it. Each pass writes a
        new result with the same iteration_path, so we return the most recent one
        rather than assuming a single result exists.
        """

        node_result = (
            AutomationNodeResult.objects.only("result")
            .filter(
                node_history__workflow_history_id=history.id,
                node_history__node_id=node.id,
                iteration_path=iteration_path,
            )
            .order_by("-node_history__started_on", "-node_history_id")
            .first()
        )

        if node_result is None:
            raise AutomationWorkflowHistoryNodeResultDoesNotExist()

        return node_result.result

    def create_workflow_history_response(
        self,
        workflow_history: AutomationWorkflowHistory,
        status_code: int,
        headers: Optional[Dict[str, str]] = None,
        body=None,
        body_type: str = RESPONSE_BODY_TYPE.EMPTY,
        source_node: Optional[AutomationNode] = None,
        is_default: bool = False,
    ) -> tuple[AutomationWorkflowHistoryResponse, bool]:
        """
        Creates the workflow response if one doesn't already exist.
        """

        try:
            with transaction.atomic():
                return (
                    AutomationWorkflowHistoryResponse.objects.create(
                        workflow_history=workflow_history,
                        status_code=status_code,
                        headers=headers or {},
                        body=body,
                        body_type=body_type,
                        source_node=source_node,
                        is_default=is_default,
                    ),
                    True,
                )
        except IntegrityError:
            return (
                AutomationWorkflowHistoryResponse.objects.get(
                    workflow_history=workflow_history
                ),
                False,
            )

    def ensure_default_response(
        self, workflow_history: AutomationWorkflowHistory
    ) -> AutomationWorkflowHistoryResponse:
        """
        Ensures the workflow history has a default empty 204 response.
        """

        response, _ = self.create_workflow_history_response(
            workflow_history,
            status_code=204,
            headers={},
            body=None,
            body_type=RESPONSE_BODY_TYPE.EMPTY,
            is_default=True,
        )
        return response

    def get_workflow_history_response(
        self, workflow_history: AutomationWorkflowHistory
    ) -> Optional[AutomationWorkflowHistoryResponse]:
        try:
            return AutomationWorkflowHistoryResponse.objects.get(
                workflow_history=workflow_history
            )
        except AutomationWorkflowHistoryResponse.DoesNotExist:
            return None

    def wait_for_workflow_response(
        self,
        workflow_history: AutomationWorkflowHistory,
        timeout_seconds: int,
    ) -> Optional[AutomationWorkflowHistoryResponse]:
        """
        Polls with bounded backoff until a response exists or the timeout expires.
        """

        deadline = time.monotonic() + timeout_seconds
        poll_interval = self.RESPONSE_POLL_INITIAL_INTERVAL_SECONDS
        while time.monotonic() < deadline:
            workflow_history.refresh_from_db(fields=["status", "completed_on"])
            if response := self.get_workflow_history_response(workflow_history):
                return response

            if workflow_history.status != HistoryStatusChoices.STARTED:
                return self.ensure_default_response(workflow_history)

            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                break

            time.sleep(min(poll_interval, remaining_seconds))
            poll_interval = min(
                poll_interval * self.RESPONSE_POLL_BACKOFF_MULTIPLIER,
                self.RESPONSE_POLL_MAX_INTERVAL_SECONDS,
            )

        return None

    def get_node_history(
        self,
        node_history_id: int,
        base_queryset: Optional[QuerySet] = None,
    ) -> AutomationNodeHistory:
        """Returns an AutomationNodeHistory by its ID."""

        if base_queryset is None:
            base_queryset = AutomationNodeHistory.objects.all()

        try:
            return base_queryset.select_related(
                "workflow_history__original_workflow__automation__workspace",
            ).get(id=node_history_id)
        except AutomationNodeHistory.DoesNotExist:
            raise AutomationNodeHistoryDoesNotExist(node_history_id)

    def _query_node_histories(
        self, base_queryset: QuerySet[AutomationNodeHistory]
    ) -> QuerySet[AutomationNodeHistory]:
        return (
            base_queryset.select_related("node", "node__workflow")
            .prefetch_related(
                Prefetch(
                    "node_results",
                    queryset=AutomationNodeResult.objects.only(
                        "id", "node_history_id", "iteration_path"
                    ),
                )
            )
            .order_by("workflow_history_id", "started_on", "id")
        )

    def _with_specific_nodes(
        self, node_histories: QuerySet[AutomationNodeHistory]
    ) -> List[AutomationNodeHistory]:
        """
        Resolves the related nodes to their specific model instances in batches.
        """

        node_histories = list(node_histories)
        nodes = [node_history.node for node_history in node_histories]
        specific_nodes = {
            node.id: node
            for node in specific_iterator(
                nodes,
                base_model=AutomationNode,
                select_related=["workflow"],
            )
        }
        service_ids = [
            node.service_id
            for node in specific_nodes.values()
            if node.service_id is not None
        ]
        specific_services_map = {
            service.id: service
            for service in ServiceHandler().get_services(
                base_queryset=Service.objects.filter(id__in=service_ids)
            )
        }
        for node in specific_nodes.values():
            service_id = node.service_id
            if service_id is not None and service_id in specific_services_map:
                node.service = specific_services_map[service_id]

        for node_history in node_histories:
            node_history.node = specific_nodes[node_history.node_id]
        return node_histories

    def get_node_histories(
        self,
        workflow_history: AutomationWorkflowHistory,
        specific: bool = False,
    ) -> QuerySet[AutomationNodeHistory] | List[AutomationNodeHistory]:
        """Returns a queryset of AutomationNodeHistory by the workflow history."""

        node_histories = self._query_node_histories(
            AutomationNodeHistory.objects.filter(workflow_history=workflow_history)
        )
        if specific:
            return self._with_specific_nodes(node_histories)
        return node_histories

    def get_node_histories_for_workflow_histories(
        self,
        workflow_history_ids: Iterable[int],
        specific: bool = False,
    ) -> QuerySet[AutomationNodeHistory] | List[AutomationNodeHistory]:
        """Returns node histories for the given workflow history ids."""

        node_histories = self._query_node_histories(
            AutomationNodeHistory.objects.filter(
                workflow_history_id__in=workflow_history_ids
            )
        )
        if specific:
            return self._with_specific_nodes(node_histories)
        return node_histories

    def get_node_history_result(
        self, node_history: AutomationNodeHistory
    ) -> AutomationNodeResult:
        """Returns the AutomationNodeResult for the given node history."""

        try:
            return AutomationNodeResult.objects.only("result").get(
                node_history=node_history
            )
        except AutomationNodeResult.DoesNotExist:
            raise AutomationWorkflowHistoryNodeResultDoesNotExist()

    def get_edge_labels(
        self, node_histories: List[AutomationNodeHistory]
    ) -> Dict[int, str]:
        """
        For each node history whose result has an edge label, return a
        mapping of `node_history_id -> label` of the edge taken.
        """

        if not node_histories:
            return {}

        results = AutomationNodeResult.objects.filter(
            node_history_id__in=[nh.id for nh in node_histories],
        ).only("node_history_id", "result")

        return {
            nr.node_history_id: label
            for nr in results
            if (label := nr.result.get("edge", {}).get("label"))
        }

    def get_destination_labels(
        self, node_histories: List[AutomationNodeHistory]
    ) -> Dict[int, Dict[str, Any]]:
        """
        For each history entry whose node redirected execution to another node
        (e.g. the "Go to node" node), return a mapping that describes the node
        it jumped to, e.g.:
            {
                "id": <destination node id>,
                "type": <destination node type>,
                "label": <destination label>,
            }`

        The destination node belongs to the published workflow copy that
        actually ran, so its id cannot be resolved against the editor workflow.
        We therefore also return its type, allowing the frontend to display a
        human-readable name from the node type registry when the node has no
        custom label.
        """

        # A node can be dispatched many times within a single run when a jump
        # loops execution back to it, so we resolve each distinct node only
        # once. Resolving a destination costs several queries, and the result
        # only depends on the node, not on the individual dispatch.
        resolved: Dict[int, Optional[Dict[str, Any]]] = {}
        labels = {}
        for nh in node_histories:
            node = nh.node
            if node.id not in resolved:
                destination = node.get_type().get_history_destination_node(node)
                resolved[node.id] = (
                    {
                        "id": destination.id,
                        "type": destination.get_type().type,
                        "label": destination.label,
                    }
                    if destination is not None
                    else None
                )
            if (destination_label := resolved[node.id]) is not None:
                labels[nh.id] = destination_label
        return labels
