import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zipfile import ZipFile

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet, Subquery
from django.utils import timezone

from celery.canvas import Signature, chain
from loguru import logger
from opentelemetry import trace

from baserow.contrib.automation.automation_dispatch_context import (
    AutomationDispatchContext,
)
from baserow.contrib.automation.constants import (
    IMPORT_SERIALIZED_IMPORTING,
    WORKFLOW_DESCRIPTION_MAX_LEN,
    WORKFLOW_NAME_MAX_LEN,
)
from baserow.contrib.automation.history.constants import (
    HISTORY_CLEANUP_BATCH_SIZE,
    HistoryStatusChoices,
)
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationWorkflowHistory,
)
from baserow.contrib.automation.models import Automation
from baserow.contrib.automation.nodes.constants import (
    AUTOMATION_PENDING_NODE_STALE_SECONDS,
)
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.signals import automation_node_updated
from baserow.contrib.automation.nodes.tasks import dispatch_node_celery_task
from baserow.contrib.automation.nodes.types import AutomationNodeDict
from baserow.contrib.automation.types import AutomationWorkflowDict
from baserow.contrib.automation.workflows.constants import (
    ALLOW_TEST_RUN_MINUTES,
    STALLED_RUN_CANCELLED_ERROR,
    STALLED_RUN_ERROR,
    STALLED_RUN_SWEEP_BATCH_SIZE,
    WORKFLOW_DIRTY_CACHE_KEY,
    WORKFLOW_TEST_CLONE_REUSE_SECONDS,
    WorkflowState,
)
from baserow.contrib.automation.workflows.exceptions import (
    AutomationWorkflowBeforeRunError,
    AutomationWorkflowDoesNotExist,
    AutomationWorkflowNotInAutomation,
    AutomationWorkflowRateLimited,
    AutomationWorkflowTooManyErrors,
)
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.automation.workflows.signals import (
    automation_workflow_before_run,
    automation_workflow_dispatch_done,
    automation_workflow_dispatch_started,
    automation_workflow_updated,
)
from baserow.contrib.automation.workflows.tasks import (
    handle_workflow_dispatch_done,
    start_workflow_celery_task,
)
from baserow.contrib.automation.workflows.types import UpdatedAutomationWorkflow
from baserow.core.cache import global_cache, local_cache
from baserow.core.deferred_callbacks import deferred_callback_context
from baserow.core.exceptions import IdDoesNotExist, UntrustedContentCannotBePublished
from baserow.core.import_export.untrusted_content import defer_untrusted_content_update
from baserow.core.registries import ImportExportConfig, subject_type_registry
from baserow.core.services.deferred_deletion import deferred_service_deletion_context
from baserow.core.storage import ExportZipFile, get_default_storage
from baserow.core.subjects import UserSubjectType
from baserow.core.telemetry.utils import baserow_trace, baserow_trace_handler
from baserow.core.trash.handler import TrashHandler
from baserow.core.types import Subject
from baserow.core.utils import (
    ChildProgressBuilder,
    MirrorDict,
    Progress,
    extract_allowed,
    find_unused_name,
    set_allowed_m2m_fields,
    split_attrs_and_m2m_fields,
)

WORKFLOW_HISTORY_RATE_LIMIT_CACHE_PREFIX = "automation_workflow_history_{}"
AUTOMATION_WORKFLOW_CACHE_LOCK_SECONDS = 5

tracer = trace.get_tracer(__name__)


@baserow_trace_handler
class AutomationWorkflowHandler:
    allowed_fields = [
        "untrusted_content",
        "name",
        "description",
        "allow_test_run_until",
        "state",
        "notification_recipients",
    ]

    def get_workflow(
        self,
        workflow_id: int,
        base_queryset: Optional[QuerySet] = None,
        for_update: bool = False,
    ) -> AutomationWorkflow:
        """
        Gets an AutomationWorkflow by its ID.

        :param workflow_id: The ID of the AutomationWorkflow.
        :param base_queryset: Can be provided to already filter or apply performance
            improvements to the queryset when it's being executed.
        :param for_update: Ensure only one update can happen at a time.
        :raises AutomationWorkflowDoesNotExist: If the workflow doesn't exist.
        :return: The model instance of the AutomationWorkflow
        """

        if base_queryset is None:
            base_queryset = AutomationWorkflow.objects.all()

        if for_update:
            base_queryset = base_queryset.select_for_update(of=("self",))

        try:
            return base_queryset.select_related("automation__workspace").get(
                id=workflow_id
            )
        except AutomationWorkflow.DoesNotExist:
            raise AutomationWorkflowDoesNotExist()

    def _get_published_workflow_cache_key(self, workflow_id: int) -> str:
        return f"wa_published_workflow_{workflow_id}"

    def _get_published_workflows_queryset(self) -> QuerySet[AutomationWorkflow]:
        """
        The workflows that count as a published version of another workflow.

        :return: The queryset of published workflows.
        """

        return AutomationWorkflow.objects.exclude(state=WorkflowState.TEST_CLONE)

    def get_published_workflow(
        self, workflow: AutomationWorkflow, with_cache: bool = True
    ) -> Optional[AutomationWorkflow]:
        """
        Gets the published AutomationWorkflow instance related to the
        provided workflow.

        :param workflow: The workflow for which the published version should
            be returned.
        :param with_cache: Whether to return a cached value, if available.
        :raises AutomationWorkflowDoesNotExist: If the workflow doesn't exist.
        :return: The published workflow, if it exists.
        """

        def _get_published_workflow(
            workflow: AutomationWorkflow,
        ) -> Optional[AutomationWorkflow]:
            latest_published = (
                self._get_published_workflows_queryset()
                .filter(automation__published_from=workflow)
                .order_by("-automation__id")
                .first()
            )
            return latest_published

        if with_cache:
            return local_cache.get(
                self._get_published_workflow_cache_key(workflow.id),
                lambda: _get_published_workflow(workflow),
            )

        return _get_published_workflow(workflow)

    def get_published_workflow_for_update(
        self, workflow: AutomationWorkflow
    ) -> Optional[AutomationWorkflow]:
        """
        Locks the workflow, then returns its published version. Publishing holds the
        same lock, so this waits for a publication in progress and returns what it
        left live. Call it inside a transaction.

        :param workflow: The draft workflow.
        :return: The published workflow, if it exists.
        """

        self.get_workflow(workflow.id, for_update=True)
        return self.get_published_workflow(workflow, with_cache=False)

    def get_state(
        self, workflow: AutomationWorkflow, with_cache: bool = True
    ) -> WorkflowState:
        """
        The state of a workflow as the API reports it: the state of its published
        version, or draft when it has none.

        :param workflow: The draft workflow. One from
            `annotate_published_workflow_data` runs no query.
        :param with_cache: Whether a cached published workflow may be used.
        :return: The state.
        """

        try:
            state = workflow.published_workflow_state
        except AttributeError:
            published_workflow = self.get_published_workflow(
                workflow, with_cache=with_cache
            )
            state = published_workflow.state if published_workflow else None
        return WorkflowState(state if state is not None else WorkflowState.DRAFT)

    def annotate_published_workflow_data(
        self, queryset: QuerySet[AutomationWorkflow]
    ) -> QuerySet[AutomationWorkflow]:
        """
        Annotates every workflow in the queryset with the `created_on` and `state` of
        its latest published workflow, selected exactly like `get_published_workflow`
        does, so that serializing many workflows doesn't execute a query per workflow.

        :param queryset: The workflow queryset to annotate.
        :return: The annotated queryset.
        """

        published_workflows = (
            self._get_published_workflows_queryset()
            .filter(automation__published_from=OuterRef("pk"))
            .order_by("-automation__id")
        )

        return queryset.annotate(
            published_workflow_created_on=Subquery(
                published_workflows.values("created_on")[:1]
            ),
            published_workflow_state=Subquery(published_workflows.values("state")[:1]),
        )

    def _invalidate_publication_caches(self, workflow: AutomationWorkflow) -> None:
        """
        Forget the cached live copy and run rate limit of a workflow. The draft's
        dirty flag is left alone: it tracks the test clone, which publishing doesn't
        replace, and an edit made during the publication must still set it.
        """

        original_workflow = workflow.get_original()

        global_cache.invalidate(
            self._get_published_workflow_cache_key(original_workflow.id)
        )
        global_cache.invalidate(
            self._get_workflow_history_rate_limit_cache_key(original_workflow)
        )

    def get_workflows(
        self, automation: Automation, base_queryset: Optional[QuerySet] = None
    ) -> QuerySet:
        """
        Returns all the AutomationWorkflows in the provided automation.
        """

        if base_queryset is None:
            base_queryset = AutomationWorkflow.objects.all()

        return base_queryset.filter(automation=automation).prefetch_related(
            "automation__workspace"
        )

    def create_workflow(self, automation: Automation, name: str) -> AutomationWorkflow:
        """
        Creates a new AutomationWorkflow.

        :param automation: The Automation the workflow belongs to.
        :param name: The name of the workflow.
        :return: The newly created AutomationWorkflow instance.
        """

        last_order = AutomationWorkflow.get_last_order(automation)

        return AutomationWorkflow.objects.create(
            automation=automation,
            name=name,
            order=last_order,
        )

    def delete_workflow(self, user: AbstractUser, workflow: AutomationWorkflow) -> None:
        """
        Deletes the specified AutomationWorkflow.

        :param workflow: The AutomationWorkflow that must be deleted.
        """

        if published_workflow := self.get_published_workflow(workflow):
            published_workflow.delete()

        TrashHandler.trash(
            user, workflow.automation.workspace, workflow.automation, workflow
        )

    def export_prepared_values(self, workflow: AutomationWorkflow) -> Dict[Any, Any]:
        """
        Return a serializable dict of prepared values for the workflow attributes.

        It is called by undo/redo ActionHandler to store the values in a way that
        could be restored later.

        :param instance: The workflow instance to export values for.
        :return: A dict of prepared values.
        """

        prepared_values = {}
        for key in self.allowed_fields:
            if key == "notification_recipients":
                prepared_values[key] = list(
                    workflow.notification_recipients.order_by("id").values_list(
                        "id", flat=True
                    )
                )
            else:
                prepared_values[key] = getattr(workflow, key)
        return prepared_values

    def update_workflow(
        self,
        workflow: AutomationWorkflow,
        triggered_by: Optional[Subject] = None,
        **kwargs,
    ) -> UpdatedAutomationWorkflow:
        """
        Updates fields of the provided AutomationWorkflow.

        :param workflow: The AutomationWorkflow that should be updated.
        :param triggered_by: Who makes the update, recorded as the starter of
            the test run when the update opens the test run window.
        :param kwargs: The fields that should be updated with their
            corresponding values.
        :return: The updated AutomationWorkflow.
        """

        original_workflow_values = self.export_prepared_values(workflow)

        allowed_values = extract_allowed(kwargs, self.allowed_fields)
        attr_fields, m2m_fields = split_attrs_and_m2m_fields(
            self.allowed_fields, workflow
        )

        # The state is a special value that should only be set on the
        # published workflow, if available.
        state = allowed_values.pop("state", None)
        if state is not None:
            with transaction.atomic():
                if published_workflow := self.get_published_workflow_for_update(
                    workflow
                ):
                    published_workflow.state = WorkflowState(state)
                    published_workflow.save(update_fields=["state"])

        previous_allow_test_run_until = workflow.allow_test_run_until
        for key, value in extract_allowed(allowed_values, attr_fields).items():
            setattr(workflow, key, value)

        # Opening the window records who opened it; closing it forgets them, so a
        # later run never names someone from an earlier window. Undo and redo
        # send every field back, as JSON, so an unchanged window keeps its starter.
        allow_test_run_until = AutomationWorkflow._meta.get_field(
            "allow_test_run_until"
        ).to_python(workflow.allow_test_run_until)
        if allow_test_run_until != previous_allow_test_run_until:
            self._set_test_run_triggered_by(
                workflow, triggered_by if workflow.allow_test_run_until else None
            )

        workflow.save()
        set_allowed_m2m_fields(allowed_values, m2m_fields, workflow)

        new_workflow_values = self.export_prepared_values(workflow)

        return UpdatedAutomationWorkflow(
            workflow, original_workflow_values, new_workflow_values
        )

    def order_workflows(
        self, automation: Automation, order: List[int], base_qs=None
    ) -> List[int]:
        """
        Assigns a new order to the workflows in an Automation application.

        A base_qs can be provided to pre-filter the workflows affected by this change.

        :param automation: The Automation that the workflows belong to.
        :param order: The new order of the workflows.
        :param base_qs: A QS that can have filters already applied.
        :raises AutomationWorkflowNotInAutomation: If the workflow is not part of the
            provided automation.
        :return: The new order of the workflows.
        """

        if base_qs is None:
            base_qs = AutomationWorkflow.objects.filter(automation=automation)

        try:
            return AutomationWorkflow.order_objects(base_qs, order)
        except IdDoesNotExist as error:
            raise AutomationWorkflowNotInAutomation(error.not_existing_id)

    def get_workflows_order(self, automation: Automation) -> List[int]:
        """
        Returns the workflows in the automation ordered by the order field.

        :param automation: The automation that the workflows belong to.
        :return: A list containing the order of the workflows in the automation.
        """

        return [workflow.id for workflow in automation.workflows.order_by("order")]

    def duplicate_workflow(
        self,
        workflow: AutomationWorkflow,
        progress_automation: Optional[ChildProgressBuilder] = None,
    ):
        """
        Duplicates an existing AutomationWorkflow instance.

        :param workflow: The AutomationWorkflow that is being duplicated.
        :param progress_automation: A progress object that can be used to
            report progress.
        :raises ValueError: When the provided workflow is not an instance of
            AutomationWorkflow.
        :return: The duplicated workflow
        """

        start_progress, export_progress, import_progress = 10, 30, 60
        progress = ChildProgressBuilder.build(progress_automation, child_total=100)
        progress.increment(by=start_progress)

        automation = workflow.automation

        import_export_config = ImportExportConfig(
            include_permission_data=True,
            reduce_disk_space_usage=False,
            exclude_sensitive_data=False,
            is_duplicate=True,
        )

        exported_workflow = self.export_workflow(
            workflow, import_export_config=import_export_config
        )

        # Set a unique name for the workflow to import back as a new one.
        exported_workflow["name"] = self.find_unused_workflow_name(
            automation, workflow.name
        )
        exported_workflow["order"] = AutomationWorkflow.get_last_order(automation)

        progress.increment(by=export_progress)

        id_mapping = defaultdict(lambda: MirrorDict())
        id_mapping["integrations"] = MirrorDict()
        id_mapping["automation_workflows"] = MirrorDict()

        new_workflow_clone = self.import_workflow(
            automation,
            exported_workflow,
            progress=progress.create_child_builder(represents_progress=import_progress),
            id_mapping=id_mapping,
            import_export_config=import_export_config,
        )

        return new_workflow_clone

    def find_unused_workflow_name(
        self, automation: Automation, proposed_name: str
    ) -> str:
        """
        Finds an unused name for a workflow in an automation.

        :param automation: The Automation instance that the workflow belongs to.
        :param proposed_name: The name that is proposed to be used.
        :return: A unique name to use.
        """

        # Since workflows can be trashed and potentially restored later,
        # when finding an unused name, we must consider the set of all
        # workflows including trashed ones.
        existing_workflow_names = list(
            AutomationWorkflow.objects_and_trash.filter(
                automation=automation
            ).values_list("name", flat=True)
        )
        return find_unused_name(
            [proposed_name], existing_workflow_names, max_length=WORKFLOW_NAME_MAX_LEN
        )

    @staticmethod
    def _is_external_import_export(config: Optional[ImportExportConfig]) -> bool:
        """Whether the workflow crosses the instance's trust boundary."""

        return not any(
            getattr(config, flag, False)
            for flag in ("is_duplicate", "is_publishing", "is_template")
        )

    def export_workflow(
        self,
        workflow: AutomationWorkflow,
        import_export_config: Optional[ImportExportConfig] = None,
        files_zip: Optional[ExportZipFile] = None,
        storage: Optional[Storage] = None,
        cache: Optional[Dict[str, Any]] = None,
    ) -> AutomationWorkflowDict:
        """
        Serializes the given workflow.

        :param workflow: The AutomationWorkflow instance to serialize.
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :param files_zip: A zip file to store files in necessary.
        :param storage: Storage to use.
        :param cache: A cache to use for storing temporary data.
        :return: The serialized version.
        """

        serialized_nodes = [
            AutomationNodeHandler().export_node(
                n,
                import_export_config=import_export_config,
                files_zip=files_zip,
                storage=storage,
                cache=cache,
            )
            for n in AutomationNodeHandler().get_nodes(workflow=workflow)
        ]

        serialized = AutomationWorkflowDict(
            id=workflow.id,
            name=workflow.name,
            description=workflow.description,
            order=workflow.order,
            nodes=serialized_nodes,
            state=workflow.state,
            graph=workflow.graph,
            # Keep user emails only on duplication
            notification_recipient_emails=(
                []
                if not getattr(import_export_config, "is_duplicate", False)
                else list(
                    workflow.notification_recipients.order_by("id").values_list(
                        "email", flat=True
                    )
                )
            ),
        )
        # Internal copies keep the restriction. An external import detects it again
        # from the imported content, and official templates are exported externally
        # but installed as internal copies, so a file must never carry it.
        if not self._is_external_import_export(import_export_config):
            serialized["untrusted_content"] = workflow.untrusted_content
        return serialized

    def _ops_count_for_import_workflow(
        self,
        serialized_workflows: List[Dict[str, Any]],
    ) -> int:
        """
        Count number of steps for the operation. Used to track task progress.
        """

        # Return zero for now, since we don't have Triggers and Actions yet.
        return 0

    def import_nodes(
        self,
        workflow: AutomationWorkflow,
        serialized_nodes: List[AutomationNodeDict],
        id_mapping: Dict[str, Dict[int, int]],
        import_export_config: Optional[ImportExportConfig] = None,
        files_zip: Optional[ZipFile] = None,
        storage: Optional[Storage] = None,
        progress: Optional[ChildProgressBuilder] = None,
        cache: Optional[Dict[str, Any]] = None,
    ) -> List[AutomationNode]:
        """
        Import nodes into the provided workflow.

        :param workflow: The AutomationWorkflow instance to import the nodes into.
        :param serialized_nodes: The serialized nodes to import.
        :param id_mapping: A map of old->new id per data type
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :param files_zip: Contains files to import if any.
        :param storage: Storage to get the files from.
        :param progress: A progress object that can be used to report progress.
        :param cache: A cache to use for storing temporary data.
        :return: A list of the newly created nodes.
        """

        imported_nodes = []

        imported_nodes = AutomationNodeHandler().import_nodes(
            workflow,
            serialized_nodes,
            id_mapping,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            progress=progress,
        )

        return imported_nodes

    @deferred_callback_context()
    def import_workflows(
        self,
        automation: Automation,
        serialized_workflows: List[AutomationWorkflowDict],
        id_mapping: Dict[str, Dict[int, int]],
        files_zip: Optional[ZipFile] = None,
        storage: Optional[Storage] = None,
        progress: Optional[ChildProgressBuilder] = None,
        cache: Optional[Dict[str, any]] = None,
        import_export_config: Optional[ImportExportConfig] = None,
    ) -> List[AutomationWorkflow]:
        """
        Import multiple workflows at once.

        :param automation: The Automation instance the new workflow should
            belong to.
        :param serialized_workflows: The serialized version of the workflows.
        :param id_mapping: A map of old->new id per data type
            when we have foreign keys that need to be migrated.
        :param files_zip: Contains files to import if any.
        :param storage: Storage to get the files from.
        :param progress: A progress object that can be used to report progress.
        :param cache: A cache to use for storing temporary data.
        :return: the newly created instances.
        """

        if import_export_config is None:
            import_export_config = ImportExportConfig(include_permission_data=False)

        if cache is None:
            cache = {}

        child_total = sum(
            self._ops_count_for_import_workflow(w) for w in serialized_workflows
        )
        progress = ChildProgressBuilder.build(progress, child_total=child_total)

        imported_workflows = []
        for serialized_workflow in serialized_workflows:
            workflow_cache = {**cache, "import_report": []}
            workflow_values = {**serialized_workflow}
            if self._is_external_import_export(import_export_config):
                workflow_values["untrusted_content"] = True
            workflow_instance = self.import_workflow_only(
                automation,
                workflow_values,
                id_mapping,
                import_export_config=import_export_config,
                files_zip=files_zip,
                storage=storage,
                progress=progress,
                cache=cache,
            )
            defer_untrusted_content_update(
                workflow_instance, workflow_cache, import_export_config
            )
            imported_workflows.append(
                [workflow_instance, serialized_workflow, workflow_cache]
            )

        for (
            workflow_instance,
            serialized_workflow,
            workflow_cache,
        ) in imported_workflows:
            self.import_nodes(
                workflow_instance,
                serialized_workflow["nodes"],
                id_mapping,
                import_export_config=import_export_config,
                files_zip=files_zip,
                storage=storage,
                progress=progress,
                cache=workflow_cache,
            )

            workflow_instance.get_graph().migrate_graph(id_mapping)

        from baserow.contrib.automation.nodes.backfill import (
            fill_imported_workflows_table_ids,
        )

        workflows = [i[0] for i in imported_workflows]
        # An export made before the tables of the test run data were kept.
        fill_imported_workflows_table_ids(workflows)
        return workflows

    def import_workflow(
        self,
        automation: Automation,
        serialized_workflow: AutomationWorkflowDict,
        id_mapping: Dict[str, Dict[int, int]],
        import_export_config: Optional[ImportExportConfig] = None,
        files_zip: Optional[ZipFile] = None,
        storage: Optional[Storage] = None,
        progress: Optional[ChildProgressBuilder] = None,
        cache: Optional[Dict[str, Any]] = None,
    ) -> AutomationWorkflow:
        """
        Creates an instance of AutomationWorkflow using the serialized version
        previously exported with `.export_workflow`.

        :param automation: The Automation instance the new workflow should
            belong to.
        :param serialized_workflow: The serialized version of the
            AutomationWorkflow.
        :param id_mapping: A map of old->new id per data type
            when we have foreign keys that need to be migrated.
        :param files_zip: Contains files to import if any.
        :param storage: Storage to get the files from.
        :param progress: A progress object that can be used to report progress.
        :param cache: A cache to use for storing temporary data.
        :return: the newly created instance.
        """

        return self.import_workflows(
            automation,
            [serialized_workflow],
            id_mapping,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            progress=progress,
            cache=cache,
        )[0]

    def import_workflow_only(
        self,
        automation: Automation,
        serialized_workflow: Dict[str, Any],
        id_mapping: Dict[str, Dict[int, int]],
        progress: Optional[ChildProgressBuilder] = None,
        import_export_config: Optional[ImportExportConfig] = None,
        **kwargs: Any,
    ):
        """Create a workflow with its serialized trust state before importing nodes."""

        if "automation_workflows" not in id_mapping:
            id_mapping["automation_workflows"] = {}

        workflow_instance = AutomationWorkflow.objects.create(
            automation=automation,
            untrusted_content=serialized_workflow.get("untrusted_content", False),
            name=serialized_workflow["name"],
            # The serializers refuse a longer description; an imported file is cut.
            description=(serialized_workflow.get("description") or "")[
                :WORKFLOW_DESCRIPTION_MAX_LEN
            ],
            order=serialized_workflow["order"],
            state=(
                WorkflowState.DRAFT
                if self._is_external_import_export(import_export_config)
                else serialized_workflow["state"] or WorkflowState.DRAFT
            ),
            graph=serialized_workflow.get("graph", {}),
        )
        if (
            recipient_emails := serialized_workflow.get(
                "notification_recipient_emails", []
            )
        ) and (workspace := workflow_instance.get_original().automation.workspace):
            workflow_instance.notification_recipients.set(
                workspace.users.filter(email__in=recipient_emails)
            )

        id_mapping["automation_workflows"][serialized_workflow["id"]] = (
            workflow_instance.id
        )

        if progress is not None:
            progress.increment(state=IMPORT_SERIALIZED_IMPORTING)

        return workflow_instance

    @baserow_trace(tracer)
    def clean_up_previously_published_automations(
        self, workflow: AutomationWorkflow
    ) -> None:
        """
        Disables the live versions of the workflow. The versions it replaces are
        removed later by `clear_old_history`: deleting them can take many seconds for
        a large workflow, so it doesn't happen when publishing.

        :param workflow: The workflow being published.
        """

        AutomationWorkflow.objects.filter(
            automation__published_from=workflow,
            state=WorkflowState.LIVE,
        ).update(state=WorkflowState.DISABLED)

    def _clone_workflow(
        self,
        workflow: AutomationWorkflow,
        state: WorkflowState | None = None,
        progress: Progress | None = None,
    ) -> Tuple[Automation, Dict]:
        """
        Creates a clone of the workflow's automation via the export/import process.

        :param workflow: The workflow to clone.
        :param state: An optional WorkflowState to assign; defaults to draft.
        :param progress: An optional progress tracker.
        :return: The cloned Automation and the id_mapping dict.
        """

        import_export_config = ImportExportConfig(
            include_permission_data=True,
            reduce_disk_space_usage=False,
            exclude_sensitive_data=False,
            is_publishing=state == WorkflowState.LIVE,
            is_duplicate=state != WorkflowState.LIVE,
        )
        default_storage = get_default_storage()
        application_type = workflow.automation.get_type()

        exported_automation = application_type.export_serialized(
            workflow.automation,
            import_export_config,
            None,
            default_storage,
            workflows=[workflow],
            copy_workspace_integrations=True,
        )

        if state:
            exported_automation["workflows"][0]["state"] = state

        progress_builder = None
        if progress:
            progress.increment(by=50)
            progress_builder = progress.create_child_builder(represents_progress=50)

        id_mapping = {"import_workspace_id": workflow.automation.workspace.id}

        cloned_automation = application_type.import_serialized(
            None,
            exported_automation,
            import_export_config,
            id_mapping,
            None,
            default_storage,
            progress_builder=progress_builder,
            published_from=workflow,
        )

        return cloned_automation, id_mapping

    @baserow_trace(tracer)
    def publish(
        self,
        workflow: AutomationWorkflow,
        progress: Optional[Progress] = None,
    ) -> AutomationWorkflow:
        """
        Publishes an Automation and a specific workflow. If the automation was
        already published, the previous versions are deleted and a new one
        is created.

        When an automation is published, a clone of the current version is
        created to avoid further modifications to the original automation
        which could affect the published version.

        :param workflow: The workflow to be published.
        :param progress: An object to track the publishing progress.
        :return: The published workflow. Its `draft_node_ids` maps the id of each
            of its nodes to the id of the draft node it was copied from.
        """

        # Make sure we are the only process to update the automation workflow
        # to prevent race conditions.
        workflow = self.get_workflow(workflow.id, for_update=True)
        if workflow.untrusted_content:
            raise UntrustedContentCannotBePublished()

        self.clean_up_previously_published_automations(workflow)

        cloned_automation, id_mapping = self._clone_workflow(
            workflow, WorkflowState.LIVE, progress
        )

        # After the commit, so a publication rolled back leaves the cached live copy.
        transaction.on_commit(lambda: self._invalidate_publication_caches(workflow))

        published_workflow = cloned_automation.workflows.first()
        if trigger := published_workflow.get_trigger():
            trigger_service = trigger.service.specific
            trigger_service.get_type().arm(trigger_service)
        published_workflow.draft_node_ids = {
            published_id: draft_id
            for draft_id, published_id in id_mapping.get(
                "automation_workflow_nodes", {}
            ).items()
        }
        return published_workflow

    def disable_workflow(self, workflow: AutomationWorkflow) -> None:
        """
        Disable the provided workflow, as well as the original workflow.
        """

        original_workflow = workflow.get_original()

        with transaction.atomic():
            # The draft is locked first, like publishing and pausing do, so a
            # concurrent pause waits instead of deadlocking.
            self.get_workflow(original_workflow.id, for_update=True)

            # The two workflows are always different because we call it only for
            # published workflows
            workflow.state = WorkflowState.DISABLED
            workflow.save(update_fields=["state"])
            original_workflow.state = WorkflowState.DISABLED
            original_workflow.save(update_fields=["state"])

        if workflow != original_workflow:
            from baserow.contrib.automation.notification_types import (
                WorkflowDisabledNotificationType,
            )

            transaction.on_commit(
                lambda: WorkflowDisabledNotificationType.notify_recipients(workflow)
            )

        automation_workflow_updated.send(self, user=None, workflow=original_workflow)

    def set_workflow_temporary_states(
        self,
        workflow,
        simulate_until_node=None,
        triggered_by: Optional[Subject] = None,
    ):
        """
        Sets the temporary states necessary to allow an unpublished workflow to be
        ran by the next event. By default a full test run is scheduled unless the
        simulate_until_node parameter is used.

        :param workflow: The workflow to consider.
        :param simulate_until_node: If set, schedules a simulation run instead.
        :param triggered_by: Who asked for the run, recorded on its history
            even when the run waits for an event.
        """

        # Always written, so a run never names the starter of an earlier one.
        fields_to_save = self._set_test_run_triggered_by(workflow, triggered_by)

        if simulate_until_node is not None:
            # Switch to simulate until the given node
            workflow.simulate_until_node = simulate_until_node

            automation_node_updated.send(self, user=None, node=simulate_until_node)

            fields_to_save.append("simulate_until_node")

        else:
            # Full test run
            workflow.allow_test_run_until = timezone.now() + timedelta(
                minutes=ALLOW_TEST_RUN_MINUTES
            )
            fields_to_save.append("allow_test_run_until")

        if fields_to_save:
            workflow.save(update_fields=fields_to_save)
            automation_workflow_updated.send(self, user=None, workflow=workflow)

    def _set_test_run_triggered_by(
        self, workflow: AutomationWorkflow, triggered_by: Optional[Subject]
    ) -> List[str]:
        """
        Sets who asked for the workflow's pending test run, without saving.

        :param workflow: The workflow waiting for its test run.
        :param triggered_by: The subject, or None to record nobody.
        :return: The fields to save.
        """

        if triggered_by is None:
            workflow.test_run_triggered_by_id = None
            workflow.test_run_triggered_by_type = UserSubjectType.type
            return ["test_run_triggered_by_id", "test_run_triggered_by_type"]

        workflow.test_run_triggered_by_id = triggered_by.id
        workflow.test_run_triggered_by_type = subject_type_registry.get_by_model(
            triggered_by
        ).type
        return ["test_run_triggered_by_id", "test_run_triggered_by_type"]

    def get_test_run_triggered_by(self, workflow) -> Optional[Subject]:
        """
        Returns who asked for the workflow's pending test run or simulation.

        :param workflow: The workflow waiting for its test run.
        :return: The subject, or None when nobody is recorded or it no longer
            exists.
        """

        if workflow.test_run_triggered_by_id is None:
            return None

        return subject_type_registry.get_subject(
            workflow.test_run_triggered_by_type, workflow.test_run_triggered_by_id
        )

    def reset_workflow_temporary_states(self, workflow):
        """
        Reset the temporary states set when we want to test or simulate a workflow.
        This should be executed after an event for this workflow is received.
        """

        fields_to_save = []
        if workflow.allow_test_run_until:
            workflow.allow_test_run_until = None
            fields_to_save.append("allow_test_run_until")

        if workflow.simulate_until_node:
            workflow.simulate_until_node = None
            fields_to_save.append("simulate_until_node")

        if workflow.test_run_triggered_by_id is not None:
            fields_to_save += self._set_test_run_triggered_by(workflow, None)

        if fields_to_save:
            workflow.save(update_fields=fields_to_save)
            automation_workflow_updated.send(self, user=None, workflow=workflow)

    @baserow_trace(tracer)
    def toggle_test_run(
        self,
        workflow: AutomationWorkflow,
        simulate_until_node: AutomationNode | None,
        triggered_by: Optional[AbstractUser] = None,
    ):
        """
        Trigger a test run if none is in progress or cancel the planned run. If the
        workflow can immediately be dispatched, it will be by this function, otherwise
        the workflow is switched in "listening" state and wait for the trigger event to
        happens. When in simulate mode, the sample data of the simulated node will be
        updated.

        :param workflow: The workflow we want to trigger the test run for.
        :param simulate_until_node: If we want to simulate until a particular node.
        :param triggered_by: The person starting the test run, recorded on its
            history entry.
        """

        if workflow.simulate_until_node is not None or workflow.allow_test_run_until:
            # We just stop waiting for the event
            self.reset_workflow_temporary_states(workflow)
            return

        if simulate_until_node is None:  # Full test
            AutomationWorkflowHandler().set_workflow_temporary_states(
                workflow, triggered_by=triggered_by
            )
            if workflow.can_be_immediately_dispatched():
                # If the service related to the trigger can immediately dispatch,
                # we immediately trigger the workflow run.
                self.async_start_workflow(workflow, triggered_by=triggered_by)
        else:
            AutomationWorkflowHandler().set_workflow_temporary_states(
                workflow,
                simulate_until_node=simulate_until_node,
                triggered_by=triggered_by,
            )
            trigger = workflow.get_trigger()

            dispatch_context = AutomationDispatchContext(
                workflow,
                # No history exists yet, start_workflow creates it. This context
                # only serves the get_sample_data() call below, which never reads
                # history, and is never used for a run. Every other context
                # needs a real history.
                history=None,
                simulate_until_node=simulate_until_node,
            )
            if workflow.can_be_immediately_dispatched() or (
                trigger.service.get_type().get_sample_data(
                    trigger.service.specific, dispatch_context
                )
                is not None
                and trigger.id != simulate_until_node.id
            ):
                # If the trigger is immediately dispatchable or if we already have
                # the sample data for it we can immediately dispatch the workflow
                # except if we are updating the trigger sample data by itself
                self.async_start_workflow(workflow, triggered_by=triggered_by)

    @baserow_trace(tracer)
    def clear_old_history(
        self,
        time_limit: Optional[float] = None,
        batch_size: int = HISTORY_CLEANUP_BATCH_SIZE,
    ) -> None:
        """
        Clears any old history entries across all workflows.

        It will delete any history entries that are older than MAX_HISTORY_DAYS
        and only keep the most recent MAX_HISTORY_ENTRIES entries, but only for
        entries older than MIN_RETENTION_DAYS. This ensures that recent history
        is always preserved for investigation, even when a workflow is misbehaving
        (e.g. running in a tight loop) and the MAX_ENTRIES limit is exceeded.

        The runs are deleted in batches that are committed one by one, so the
        batches already deleted stay deleted if the pass is stopped halfway.

        Once the time limit is used up no new batch is started, and the rest is
        left for the next pass. The age rule gets at most half of it, the count
        rule gets what is left and never less than half, so neither rule can
        starve the other. Each rule deletes at least one batch per pass when it
        has anything to delete: a batch of runs, or a batch of their node
        histories when they have so many that these are deleted on their own.

        The published copies without history are cleaned up on every pass, also
        on one that stopped on the time limit. That is safe because a partial pass
        deletes a subset of the runs a full pass deletes, so it can only keep more
        copies, never fewer.

        :param time_limit: The seconds after which no new batch is started.
            `None` means no limit.
        :param batch_size: The maximum number of runs to delete per transaction.
        """

        started = time.monotonic()
        history_handler = AutomationHistoryHandler()

        # Delete all history entries older than max days
        oldest_history_date = timezone.now() - timedelta(
            days=settings.AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS
        )
        deleted_old, stopped_old = history_handler.delete_entries_older_than(
            oldest_history_date,
            batch_size=batch_size,
            time_limit=None if time_limit is None else time_limit / 2,
        )

        # Delete history entries beyond max entries, but only if they are also
        # older than min retention days. It always runs, also when the age rule
        # stopped on its share of the time limit.
        max_entries = settings.AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES
        recent_threshold = timezone.now() - timedelta(
            days=settings.AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS
        )
        deleted_over, stopped_over = history_handler.delete_entries_over_max_count(
            max_entries,
            recent_threshold,
            batch_size=batch_size,
            time_limit=(
                None
                if time_limit is None
                else max(time_limit - (time.monotonic() - started), time_limit / 2)
            ),
        )

        message = (
            f"Automation history cleanup deleted {deleted_old} runs older than "
            f"{settings.AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS} days and "
            f"{deleted_over} runs over the limit of {max_entries} per workflow."
        )
        if stopped_old or stopped_over:
            message += (
                " It stopped on its time budget and may have left runs, the next "
                "pass continues where it left off."
            )
        logger.info(message)

        # Clean up published automations that no longer have any history entries
        empty_published = (
            Automation.objects.filter(
                published_from__isnull=False,
            )
            .exclude(workflows__cloned_workflow_histories__isnull=False)
            # _ensure_published_for_run() is called to potentially create a
            # test clone just before calling before_run(). We need to
            # ensure the newly created clone isn't deleted prematurely.
            .exclude(
                workflows__state=WorkflowState.TEST_CLONE,
                created_on__gte=timezone.now() - timedelta(seconds=5),
            )
        )

        # Keep the newest published copy of each workflow whatever its state, so a
        # paused or disabled workflow keeps the version it was paused or disabled with.
        active_published_ids = list(
            AutomationWorkflow.objects.filter(
                automation__published_from__isnull=False,
            )
            .exclude(state=WorkflowState.TEST_CLONE)
            .order_by("automation__published_from_id", "-automation_id")
            .distinct("automation__published_from_id")
            .values_list("automation_id", flat=True)
        )
        if active_published_ids:
            empty_published = empty_published.exclude(id__in=active_published_ids)

        with deferred_service_deletion_context():
            empty_published.delete()

    @baserow_trace(tracer)
    def mark_failure_for_timed_out_history(self) -> None:
        """
        If an history entry is still not finished after a certain duration, this execution
        is marked as failed.

        Time spent in a Wait node does not count: a run that has a node history
        with a `resume_at` inside the timeout window or in the future is left
        alone. `resume_at` stays on a node history after the node resumed, so a
        run whose wait has not ended is skipped, and a run that resumed gets the
        full timeout again from the moment its wait was due. A run whose latest
        `resume_at` is older than the timeout is timed out as before, including
        a node still waiting that long after its `resume_at`.
        """

        now = timezone.now()
        max_history_date = now - timedelta(
            hours=settings.AUTOMATION_WORKFLOW_TIMEOUT_HOURS
        )

        error = "This workflow took too long and was timed out."
        cancelled_error = (
            "Cancellation was requested and the run was force-stopped after timing out."
        )

        # Written as an `Exists` so that the condition applies to a single node
        # row of the run, the same shape as in `_get_stall_candidates`.
        has_resume_in_window = Exists(
            AutomationNodeHistory.objects.filter(
                workflow_history=OuterRef("pk"),
                resume_at__gte=max_history_date,
            )
        )

        timed_out_histories = AutomationWorkflowHistory.objects.filter(
            ~has_resume_in_window,
            status=HistoryStatusChoices.STARTED,
            started_on__lt=max_history_date,
        )

        # The ids are snapshotted so the node histories below are resolved for
        # exactly the runs handled by this sweep. Every write stays guarded on
        # the run still being `STARTED`, so a run resolved between this read and
        # the write (dispatch-done handler, runner-side cancellation) is left
        # alone rather than rewritten as timed out.
        workflow_history_ids = list(timed_out_histories.values_list("id", flat=True))
        if not workflow_history_ids:
            return

        # A run whose cancellation was requested but never noticed by the runner
        # (hung node, dead worker) resolves as cancelled rather than as a generic
        # timeout error, which is what the requester was waiting for. The flag is
        # re-read at update time instead of taken from the snapshot, so a request
        # that lands after the read is honoured. One that lands between the two
        # updates matches neither and is picked up as cancelled by the next sweep.
        timed_out_histories.filter(
            id__in=workflow_history_ids,
            cancellation_requested_on__isnull=False,
        ).update(
            status=HistoryStatusChoices.CANCELLED,
            message=cancelled_error,
            completed_on=now,
        )

        timed_out_histories.filter(
            id__in=workflow_history_ids,
            cancellation_requested_on__isnull=True,
        ).update(
            status=HistoryStatusChoices.ERROR,
            message=error,
            completed_on=now,
        )

        # A waiting node only reaches this point when its `resume_at` is older
        # than the timeout, so its resume is long overdue: it times out with
        # the run, and a late resume task finds the run resolved and leaves it
        # alone.
        AutomationNodeHistory.objects.filter(
            workflow_history_id__in=workflow_history_ids,
            status__in=(HistoryStatusChoices.STARTED, HistoryStatusChoices.WAITING),
        ).update(
            status=HistoryStatusChoices.ERROR,
            message=error,
            completed_on=now,
        )

    def _get_stall_candidates(
        self, now: datetime, threshold: datetime
    ) -> QuerySet[AutomationWorkflowHistory]:
        """
        Returns the `STARTED` runs that look dead: the run is still open, but
        its last sign of activity is older than `threshold`.

        The last sign of activity is the latest of these timestamps: when the
        run started, when any of its nodes started, and when any of its nodes
        completed. A completed node does not make the run finished, it only
        shows the run was alive at that moment. The next node should start
        right after, so a run whose last node completed long ago and that has
        no newer node is stuck between two nodes.

        A node that is still running has no `completed_on` yet, so only its
        `started_on` counts. That is what catches a parent node waiting on a
        deferred child whose result never arrived.

        A run with a waiting node is left alone while that node's resume is not
        overdue by more than the grace: a Wait node can idle for hours by design,
        and the recovery of a lost resume which runs in the periodic cleanup,
        gets two tries inside the grace. A run whose resume keeps failing after
        that is stalled like any other.

        :param now: The current time, from which the waiting grace is computed.
        :param threshold: Runs with progress at or after this time are excluded.
        :return: The stalled runs. Callers that need a specific order set it.
        """

        # A lost resume is re-queued by the periodic cleanup once the node is
        # `AUTOMATION_PENDING_NODE_STALE_SECONDS` overdue. The cleanup only runs
        # once per interval, so its first try can land up to one interval later
        # and its second try one interval after that. Two intervals give the
        # recovery two tries before the run counts as stalled: 75 + 2 * 60 = 195
        # minutes with the defaults.
        waiting_grace = timedelta(
            seconds=AUTOMATION_PENDING_NODE_STALE_SECONDS
        ) + 2 * timedelta(
            minutes=settings.AUTOMATION_WORKFLOW_HISTORY_CLEANUP_INTERVAL_MINUTES
        )
        # Written as an `Exists` so that both conditions apply to the same node
        # row: an `exclude()` across the multi-valued relation would not tie
        # them together.
        has_waiting_node_in_grace = Exists(
            AutomationNodeHistory.objects.filter(
                workflow_history=OuterRef("pk"),
                status=HistoryStatusChoices.WAITING,
                resume_at__gte=now - waiting_grace,
            )
        )

        # `exclude()` across the relation means "has no node row matching",
        # and does not match a NULL `completed_on`.
        return (
            AutomationWorkflowHistory.objects.filter(
                status=HistoryStatusChoices.STARTED,
                started_on__lt=threshold,
            )
            .exclude(node_histories__started_on__gte=threshold)
            .exclude(node_histories__completed_on__gte=threshold)
            .filter(~has_waiting_node_in_grace)
        )

    @baserow_trace(tracer)
    def mark_failure_for_stalled_history(self) -> int:
        """
        Resolves the runs that stopped making progress for longer than
        `AUTOMATION_RUN_STALL_TIMEOUT_MINUTES`. The runner moves from one node to
        the next by publishing a Celery task, and nothing records that handoff:
        if the publish is lost or the worker dies after receiving the task, the
        run would stay `started` until the run timeout labels it as too long.

        Nothing is re-run, since a node can have side effects. A run that was
        only delayed, not lost, finds itself resolved when its next task is
        picked up and stops there.

        At most `STALLED_RUN_SWEEP_BATCH_SIZE` runs are resolved per call, the
        oldest first; the next call takes the rest.

        :return: The number of runs this call resolved.
        """

        now = timezone.now()
        threshold = now - timedelta(
            minutes=settings.AUTOMATION_RUN_STALL_TIMEOUT_MINUTES
        )

        workflow_history_ids = list(
            self._get_stall_candidates(now, threshold)
            .order_by("started_on", "id")
            .values_list("id", flat=True)[:STALLED_RUN_SWEEP_BATCH_SIZE]
        )
        if not workflow_history_ids:
            return 0

        # The writes go through a flat queryset on the ids read above, each
        # guarded on the run still being `STARTED`, so a run resolved between
        # the read and the write (dispatch-done handler, runner-side
        # cancellation) is left alone. The cancellation flag is re-read at write
        # time, so a request that lands after the read is honoured.
        still_started_histories = AutomationWorkflowHistory.objects.filter(
            id__in=workflow_history_ids,
            status=HistoryStatusChoices.STARTED,
        )
        still_started_histories.filter(cancellation_requested_on__isnull=False).update(
            status=HistoryStatusChoices.CANCELLED,
            message=STALLED_RUN_CANCELLED_ERROR,
            completed_on=now,
        )
        still_started_histories.filter(cancellation_requested_on__isnull=True).update(
            status=HistoryStatusChoices.ERROR,
            message=STALLED_RUN_ERROR,
            completed_on=now,
        )

        # Only the runs this call changed: a run that finished on its own in the
        # meantime already sent its own event.
        resolved_histories = list(
            AutomationWorkflowHistory.objects.filter(
                id__in=workflow_history_ids,
                completed_on=now,
                message__in=(STALLED_RUN_ERROR, STALLED_RUN_CANCELLED_ERROR),
            ).select_related("original_workflow__automation")
        )
        if not resolved_histories:
            return 0

        # Closes the half-open row of a parent waiting on a lost deferred child,
        # and an overdue waiting node, whose resume task then finds the run
        # resolved and leaves it alone.
        AutomationNodeHistory.objects.filter(
            workflow_history_id__in=[history.id for history in resolved_histories],
            status__in=(HistoryStatusChoices.STARTED, HistoryStatusChoices.WAITING),
        ).update(
            status=HistoryStatusChoices.ERROR,
            message=STALLED_RUN_ERROR,
            completed_on=now,
        )

        # No default response is created: every response waiter (an HTTP
        # trigger waiting for a response, a parent waiting on a child run) gives
        # up within seconds, long before a run counts as stalled.
        for history in resolved_histories:
            automation_workflow_dispatch_done.send(
                sender=None,
                workflow_history=history,
            )

        return len(resolved_histories)

    @baserow_trace(tracer)
    def count_runs_newly_stalled(self) -> int:
        """
        Counts the `STARTED` runs whose last progress became older than
        `AUTOMATION_RUN_STALL_WARNING_MINUTES` during the last stall sweep
        interval, so each run is counted once, by one sweep. Used to tell a
        backed-up queue apart from a lost task: nothing is resolved.

        :return: The number of runs that newly crossed the warning threshold.
        """

        now = timezone.now()
        threshold = now - timedelta(
            minutes=settings.AUTOMATION_RUN_STALL_WARNING_MINUTES
        )
        previous_threshold = threshold - timedelta(
            minutes=settings.AUTOMATION_RUN_STALL_SWEEP_INTERVAL_MINUTES
        )
        return (
            self._get_stall_candidates(now, threshold)
            .exclude(
                id__in=self._get_stall_candidates(now, previous_threshold).values("id")
            )
            .count()
        )

    def _ensure_published_for_run(
        self, workflow: AutomationWorkflow
    ) -> AutomationWorkflow:
        """
        Ensure an up-to-date cloned automation exists for test runs.

        The cloned workflow is used by the history, which decouples the
        history's workflow from the draft or published workflow.
        """

        latest_clone = (
            AutomationWorkflow.objects.filter(
                state=WorkflowState.TEST_CLONE, automation__published_from=workflow
            )
            .order_by("-automation__id")
            .first()
        )

        is_dirty_key = WORKFLOW_DIRTY_CACHE_KEY.format(workflow.id)
        # A missing flag counts as a change. The flags expire, and a copy that may
        # be older than the workflow must not be tested in its place.
        is_dirty = global_cache.get(is_dirty_key, default=True)

        # If the clone exists and the workflow hasn't been updated since,
        # use that existing clone's workflow.
        if not is_dirty and latest_clone:
            cloned_workflow = latest_clone
        else:
            cloned_automation, _ = self._clone_workflow(
                workflow, WorkflowState.TEST_CLONE
            )
            cloned_workflow = cloned_automation.workflows.first()
            global_cache.update(
                is_dirty_key,
                lambda _: False,
                timeout=WORKFLOW_TEST_CLONE_REUSE_SECONDS,
            )

        return cloned_workflow

    def _get_workflow_history_rate_limit_cache_key(
        self, original_workflow: AutomationWorkflow
    ) -> str:
        return WORKFLOW_HISTORY_RATE_LIMIT_CACHE_PREFIX.format(original_workflow.id)

    def _get_histories_for_current_workflow_version(self, workflow: AutomationWorkflow):
        original_workflow = workflow.get_original()
        histories = AutomationHistoryHandler().get_workflow_histories(original_workflow)

        if workflow != original_workflow:
            histories = histories.filter(started_on__gte=workflow.created_on)

        return histories

    def _get_rate_limit_histories(
        self, workflow: AutomationWorkflow, oldest_start_window: datetime
    ) -> List[Tuple[datetime, str, bool]]:
        """
        The runs `_check_is_rate_limited` counts: those that started inside the
        largest window, and the unfinished ones that are working. A waiting run
        only counts by its start time, so one that started before the largest
        window is left out, and runs parked for days are not loaded on every new
        event.

        :param workflow: The workflow whose runs are counted.
        :param oldest_start_window: The start of the largest window.
        :return: The start time, status and whether a node is waiting, per run.
        """

        return list(
            self._get_histories_for_current_workflow_version(workflow)
            .annotate(
                is_waiting=Exists(
                    AutomationNodeHistory.objects.filter(
                        workflow_history=OuterRef("pk"),
                        status=HistoryStatusChoices.WAITING,
                    )
                )
            )
            .filter(
                Q(started_on__gte=oldest_start_window)
                | Q(status=HistoryStatusChoices.STARTED, is_waiting=False)
            )
            .order_by()
            .values_list("started_on", "status", "is_waiting")
        )

    def _check_is_rate_limited(self, workflow: AutomationWorkflow) -> bool:
        """
        Checks workflow histories against the configured rate limit windows.

        The histories are fetched once for the largest configured window and each
        smaller window is evaluated in Python to avoid issuing one COUNT query per
        configured rate limit.

        A run counts in a window when it started inside it, or when it is still
        unfinished. A run whose node is waiting (a Wait node) is unfinished for as
        long as the wait lasts, but it is not using a worker, so it only counts by
        its start time: otherwise ten waiting runs would refuse every new event.

        Raises AutomationWorkflowRateLimited when the workflow exceeds one of the
        configured rate limits.
        """

        rate_limits = settings.AUTOMATION_WORKFLOW_RATE_LIMITS
        if not rate_limits:
            return False

        now = timezone.now()
        largest_window_seconds = max(
            window_seconds for _, window_seconds in rate_limits
        )
        history_windows = self._get_rate_limit_histories(
            workflow, now - timedelta(seconds=largest_window_seconds)
        )

        for max_runs, window_seconds in rate_limits:
            start_window = now - timedelta(seconds=window_seconds)
            if (
                sum(
                    started_on >= start_window
                    or (status == HistoryStatusChoices.STARTED and not is_waiting)
                    for started_on, status, is_waiting in history_windows
                )
                >= max_runs
            ):
                raise AutomationWorkflowRateLimited(
                    "The workflow was rate limited due to too many recent or "
                    f"unfinished runs. Limit exceeded: {max_runs} runs in "
                    f"{window_seconds} seconds."
                )

        return False

    def _check_too_many_errors(self, workflow: AutomationWorkflow) -> bool:
        """
        Checks if the given workflow has too many recent or consecutive errors.
        If so, raises AutomationWorkflowTooManyErrors.
        """

        # Only check for live (published) workflows
        if not workflow.automation.published_from_id:
            return False

        max_errors = settings.AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS
        error_limits = settings.AUTOMATION_WORKFLOW_ERROR_LIMITS

        now = timezone.now()

        # Single query for all checks. A run that failed without the workflow
        # being at fault, such as one refused because too many runs were
        # waiting, neither counts as an error nor breaks a series of them.
        qs = (
            self._get_histories_for_current_workflow_version(workflow)
            .exclude(status=HistoryStatusChoices.STARTED)
            .exclude(excluded_from_error_limits=True)
        )

        if error_limits:
            oldest_start_window = now - timedelta(
                seconds=max(window_seconds for _, window_seconds in error_limits)
            )
            qs = qs.filter(started_on__gte=oldest_start_window)

        histories = list(qs.order_by("-started_on").values_list("started_on", "status"))

        # Consecutive errors check
        latest_statuses = [status for _, status in histories[: max_errors + 1]]
        latest_error_count = latest_statuses.count(HistoryStatusChoices.ERROR)
        if latest_error_count > max_errors:
            raise AutomationWorkflowTooManyErrors(
                "The workflow was disabled due to too many consecutive errors. "
                f"Limit exceeded: {max_errors} consecutive errors."
            )

        if not error_limits:
            return False

        # Time-window errors check
        error_timestamps = [t for t, s in histories if s == HistoryStatusChoices.ERROR]
        for max_errors_limit, window_seconds in error_limits:
            start_window = now - timedelta(seconds=window_seconds)
            if sum(t >= start_window for t in error_timestamps) > max_errors_limit:
                raise AutomationWorkflowTooManyErrors(
                    "The workflow was disabled due to too many recent errors. "
                    f"Limit exceeded: {max_errors_limit} errors in "
                    f"{window_seconds} seconds."
                )

        return False

    def before_run(self, workflow: AutomationWorkflow) -> None:
        """
        Runs pre-flight checks  and actions before a workflow is allowed to run.

        Each check may raise a subclass of the AutomationWorkflowBeforeRunError error.
        """

        original_workflow = workflow.get_original()

        # If we don't come from an event, we need to reset the states to prevent
        # another execution
        self.reset_workflow_temporary_states(original_workflow)

        self._check_too_many_errors(workflow)

        self._check_is_rate_limited(workflow)

        automation_workflow_before_run.send(sender=self, workflow=workflow)

    @baserow_trace(tracer)
    def async_start_workflow(
        self,
        workflow: AutomationWorkflow,
        event_payload: Optional[List[Dict]] = None,
        triggered_by: Optional[AbstractUser] = None,
        defer_scheduling: bool = False,
    ) -> Optional[AutomationWorkflowHistory]:
        """
        Starts the provided workflow.

        :param workflow: The AutomationWorkflow ID that should be executed.
        :param event_payload: The payload from the action.
        :param triggered_by: The person who started the run, recorded on the
            history entry.
        :param defer_scheduling: Whether the caller will compose the workflow into
            another Celery canvas.
        """

        error = None
        history_status = HistoryStatusChoices.ERROR
        create_history_entry = True

        simulate_until_node = (
            workflow.get_graph().get_point(workflow.simulate_until_node_id)
            if workflow.simulate_until_node_id
            else None
        )

        is_test_run = (
            workflow.is_original() or workflow.state == WorkflowState.TEST_CLONE
        )

        if workflow.is_original() and simulate_until_node is None:
            workflow = self._ensure_published_for_run(workflow)

        original_workflow = workflow.get_original()

        try:
            self.before_run(workflow)
        except AutomationWorkflowRateLimited as e:
            history_cache_timeout = (
                settings.AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS
            )
            history_cache_key = self._get_workflow_history_rate_limit_cache_key(
                original_workflow
            )

            error = str(e)
            # We create an history entry only if we don't have a value in the cache
            # It limits the number of created history entry to one every
            # AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS seconds
            if global_cache.get(
                history_cache_key, default=True, timeout=history_cache_timeout
            ):
                # Set the value to prevent next executions
                global_cache.update(
                    history_cache_key,
                    lambda v: False,
                    timeout=history_cache_timeout,
                )
            else:
                create_history_entry = False
        except AutomationWorkflowTooManyErrors as e:
            error = str(e)
            history_status = HistoryStatusChoices.DISABLED
            self.disable_workflow(workflow)
        except AutomationWorkflowBeforeRunError as e:
            error = str(e)
        except Exception as e:
            error = f"Unknown exception: {str(e)}"

        if error:
            if create_history_entry and simulate_until_node is None:
                now = timezone.now()

                history = AutomationHistoryHandler().create_workflow_history(
                    original_workflow=original_workflow,
                    workflow=workflow,
                    is_test_run=is_test_run,
                    started_on=now,
                    completed_on=now,
                    message=error,
                    status=history_status,
                    triggered_by=triggered_by,
                )
                AutomationHistoryHandler().ensure_default_response(history)
                return history
            return

        history = AutomationHistoryHandler().create_workflow_history(
            original_workflow=original_workflow,
            workflow=workflow,
            started_on=timezone.now(),
            is_test_run=is_test_run,
            event_payload=event_payload,
            simulate_until_node=simulate_until_node,
            triggered_by=triggered_by,
        )

        automation_workflow_dispatch_started.send(
            sender=None,
            workflow_history=history,
        )

        if not defer_scheduling:
            transaction.on_commit(
                lambda: start_workflow_celery_task.delay(workflow.id, history.id)
            )
        return history

    @baserow_trace(tracer)
    def start_workflow(
        self,
        workflow: AutomationWorkflow,
        history: AutomationWorkflowHistory,
    ) -> Signature:
        """Runs the workflow."""

        return chain(
            dispatch_node_celery_task.si(
                workflow.get_trigger().id,
                history.id,
            ),
            handle_workflow_dispatch_done.si(
                history_id=history.id,
                simulate_until_node_id=history.simulate_until_node_id,
            ),
        )
