import time
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from datetime import datetime, timezone
from queue import Empty, Queue
from typing import Any, NamedTuple, Type

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import DEFAULT_DB_ALIAS
from django.db.models import Exists, OuterRef, QuerySet

from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger
from rest_framework import serializers

from baserow.api.errors import (
    ERROR_GROUP_DOES_NOT_EXIST,
    ERROR_PERMISSION_DENIED,
    ERROR_USER_NOT_IN_GROUP,
)
from baserow.api.generative_ai.errors import ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE
from baserow.config.db_routers import set_db_alias
from baserow.contrib.database.api.fields.errors import ERROR_FIELD_DOES_NOT_EXIST
from baserow.contrib.database.api.views.errors import ERROR_VIEW_DOES_NOT_EXIST
from baserow.contrib.database.fields.exceptions import FieldDoesNotExist
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.operations import ListFieldsOperationType
from baserow.contrib.database.rows.exceptions import RowDoesNotExist
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.rows.signals import rows_ai_values_generation_error
from baserow.contrib.database.table.models import GeneratedTableModel
from baserow.contrib.database.views.exceptions import ViewDoesNotExist
from baserow.contrib.database.views.handler import ViewHandler
from baserow.core.ai_provider.resolution import (
    clear_ai_provider_state_cache,
    get_ai_provider_state,
)
from baserow.core.exceptions import (
    PermissionException,
    UserNotInWorkspace,
    WorkspaceDoesNotExist,
)
from baserow.core.generative_ai.exceptions import (
    GenerativeAIPromptError,
    ModelDoesNotBelongToType,
    get_user_friendly_error_message,
    is_provider_fault,
)
from baserow.core.generative_ai.usage import (
    AIUsageLimitExceeded,
    ai_usage_context,
    notify_ai_usage_preparing,
)
from baserow.core.handler import CoreHandler
from baserow.core.job_types import _empty_transaction_context
from baserow.core.jobs.exceptions import MaxJobCountExceeded
from baserow.core.jobs.models import JobQuerySet
from baserow.core.jobs.registries import JobType
from baserow.core.task_limits import task_checkpoint, use_task_deadline
from baserow.core.utils import ChildProgressBuilder
from baserow_premium.api.fields.errors import (
    ERROR_AI_FIELD_PROMPT_INVALID,
    ERROR_AI_FIELD_READ_ONLY,
)
from baserow_premium.api.fields.serializers import GenerateAIValuesJobPluginDataField

from .constants import (
    AI_FIELD_USAGE_FEATURE,
    GENERATE_AI_VALUES_JOB_USAGE_REFERENCE,
)
from .exceptions import (
    AIFieldEmptyPromptError,
    AIFieldPromptInvalidError,
    AIFieldProviderError,
    AIFieldReadOnlyError,
)
from .handler import AIFieldHandler
from .models import AIField, AIFieldScheduledUpdate, GenerateAIValuesJob
from .visitors import get_ai_prompt_error

# One pool per process, so jobs running side by side on threads share the cap.
_generation_executor = ThreadPoolExecutor(
    settings.BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS,
    thread_name_prefix="ai-field-generation",
)


class AIValueUpdate(NamedTuple):
    row: Type[GeneratedTableModel]
    result: Any | Exception
    start_at: datetime
    end_at: datetime


class GenerateAIValuesJobType(JobType):
    type = "generate_ai_values"
    model_class = GenerateAIValuesJob
    max_count = 3

    api_exceptions_map = {
        UserNotInWorkspace: ERROR_USER_NOT_IN_GROUP,
        WorkspaceDoesNotExist: ERROR_GROUP_DOES_NOT_EXIST,
        ViewDoesNotExist: ERROR_VIEW_DOES_NOT_EXIST,
        FieldDoesNotExist: ERROR_FIELD_DOES_NOT_EXIST,
        AIFieldPromptInvalidError: ERROR_AI_FIELD_PROMPT_INVALID,
        AIFieldReadOnlyError: ERROR_AI_FIELD_READ_ONLY,
        ModelDoesNotBelongToType: ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE,
    }
    job_exceptions_map = {
        # A refusal, like when the workspace has no AI credits left, tells the
        # user why, and isn't an unexpected error.
        AIUsageLimitExceeded: "{e}",
        # The rows that failed were already reported to the user with this error.
        AIFieldProviderError: "{e}",
        PermissionException: ERROR_PERMISSION_DENIED[2],
        AIFieldReadOnlyError: ERROR_AI_FIELD_READ_ONLY[2],
        ViewDoesNotExist: ERROR_VIEW_DOES_NOT_EXIST[2],
    }
    request_serializer_field_names = [
        "field_id",
        "row_ids",
        "view_id",
        "only_empty",
        "is_auto_update",
    ]
    serializer_field_names = [*request_serializer_field_names, "plugin_data"]
    request_serializer_field_overrides = {
        "field_id": serializers.IntegerField(
            help_text="The ID of the AI field to generate values for.",
        ),
        "row_ids": serializers.ListField(
            child=serializers.IntegerField(),
            required=False,
            help_text="The IDs of the rows to generate AI values for. If not "
            "provided, all rows in the view or table will be processed.",
        ),
        "view_id": serializers.IntegerField(
            required=False,
            help_text="The ID of the view to generate AI values for. If not provided, "
            "the entire table will be processed.",
        ),
        "only_empty": serializers.BooleanField(
            required=False,
            help_text="Whether to only generate AI values for rows where the "
            "field is empty.",
        ),
        "is_auto_update": serializers.BooleanField(
            required=False,
            read_only=True,
            help_text="Indicates if the job has been created because values in a "
            "dependent field changed.",
        ),
    }
    serializer_field_overrides = {
        **request_serializer_field_overrides,
        "plugin_data": GenerateAIValuesJobPluginDataField(
            help_text="Data that plugins provide for this job, keyed by plugin type."
        ),
    }

    def _get_running_jobs(self, job) -> JobQuerySet:
        return (
            super()
            ._get_running_jobs(job)
            .filter(row_ids__isnull=True)
            .select_related("field")
        )

    def _can_schedule_or_raise(
        self, running_jobs: JobQuerySet, job: GenerateAIValuesJob
    ):
        # No limits when specific row IDs are provided
        if job.row_ids or job.is_auto_update:
            return

        super()._can_schedule_or_raise(running_jobs, job)

        # No more than 1 job per field
        for running_job in running_jobs:
            if running_job.field_id == job.field_id:
                raise MaxJobCountExceeded(
                    f"You can only launch 1 {self.type} job(s) at "
                    "the same time for the same field."
                )

    def transaction_atomic_context(self, job: GenerateAIValuesJob):
        # We want to commit a row at a time to provide faster feedback to the user.
        return _empty_transaction_context()

    def _filter_empty_values(
        self, queryset: QuerySet[GeneratedTableModel], ai_field: AIField
    ) -> QuerySet[GeneratedTableModel]:
        """
        Filters the given queryset to only include rows where the given AI field is
        empty.

        :param queryset: The queryset to filter.
        :param ai_field: The AI field to check for emptiness.
        :return: The filtered queryset.
        """

        baserow_field_type = ai_field.get_type().get_baserow_field_type(ai_field)
        model_field = baserow_field_type.get_model_field(ai_field)
        q = ai_field.get_type().empty_query(
            ai_field.db_column,
            model_field,
            ai_field,
        )
        return queryset.filter(q)

    def _get_field(self, field_id: int) -> AIField:
        """
        Returns the AI field with the given ID.

        :param field_id: The ID of the AI field to retrieve.
        :return: The AI field instance.
        :raises FieldDoesNotExist: If the field does not exist.
        """

        return FieldHandler().get_field(
            field_id,
            base_queryset=AIField.objects.all()
            .select_related("table__database__workspace")
            .prefetch_related("select_options"),
        )

    def prepare_values(self, values, user):
        ai_field = self._get_field(values["field_id"])

        model = ai_field.table.get_model()
        req_row_ids = values.get("row_ids")
        view_id = values.get("view_id")

        # Create the job instance without saving it yet, so we can use its mode property
        unsaved_job = GenerateAIValuesJob(**values)
        prepared_values = {
            "field_id": ai_field.id,
        }

        view = None
        if unsaved_job.mode == GenerateAIValuesJob.MODES.VIEW:
            view = ViewHandler().get_view_as_user(
                user, view_id, table_id=ai_field.table.id
            )
        AIFieldHandler.check_can_generate_values(user, ai_field, model=model, view=view)

        AIFieldHandler.get_valid_model_type_or_raise(ai_field)

        # Validate here rather than in the API views so every entry point
        # (dedicated endpoint, generic /jobs/ endpoint) shares the invariant.
        prompt_error = get_ai_prompt_error(ai_field.ai_prompt, ai_field.table_id)
        if prompt_error:
            raise AIFieldPromptInvalidError(prompt_error)

        if unsaved_job.mode == GenerateAIValuesJob.MODES.AUTO_UPDATE:
            if not AIFieldScheduledUpdate.objects.filter(field_id=ai_field.id).exists():
                raise ValueError("No rows scheduled for AI field auto update.")
            prepared_values["is_auto_update"] = True
        elif unsaved_job.mode == GenerateAIValuesJob.MODES.ROWS:
            found_rows_ids = (
                RowHandler().get_rows(model, req_row_ids).values_list("id", flat=True)
            )
            if len(found_rows_ids) != len(req_row_ids):
                raise RowDoesNotExist(
                    sorted(list(set(req_row_ids) - set(found_rows_ids)))
                )
            prepared_values["row_ids"] = req_row_ids
        elif unsaved_job.mode == GenerateAIValuesJob.MODES.VIEW:
            prepared_values["view_id"] = view_id

        prepared_values["only_empty"] = values.get("only_empty", False)

        return prepared_values

    def get_filters_serializer(self) -> Type[serializers.Serializer] | None:
        """
        Adds the ability to filter GenerateAIValuesJob by AI field ID.

        :return: A serializer class extending JobTypeFiltersSerializer.
        """

        from baserow_premium.api.fields.serializers import (
            GenerateAIValuesJobFiltersSerializer,
        )

        return GenerateAIValuesJobFiltersSerializer

    def run(self, job: GenerateAIValuesJob, progress):
        set_db_alias(DEFAULT_DB_ALIAS)
        clear_ai_provider_state_cache()

        user = job.user

        ai_field = self._get_field(job.field_id)
        table = ai_field.table
        workspace = table.database.workspace
        model = table.get_model()
        row_handler = RowHandler()
        CoreHandler().check_permissions(
            job.user,
            ListFieldsOperationType.type,
            workspace=workspace,
            context=ai_field.table,
        )

        view = None
        if job.mode == GenerateAIValuesJob.MODES.VIEW:
            view = ViewHandler().get_view_as_user(user, job.view_id, table_id=table.id)
        AIFieldHandler.check_can_generate_values(user, ai_field, model=model, view=view)

        if job.mode == GenerateAIValuesJob.MODES.VIEW:
            rows = ViewHandler().get_queryset(user, view)
        elif job.mode == GenerateAIValuesJob.MODES.TABLE:
            rows = model.objects.all()
        elif job.mode == GenerateAIValuesJob.MODES.AUTO_UPDATE:
            rows = model.objects.filter(
                Exists(
                    AIFieldScheduledUpdate.objects.filter(
                        field_id=ai_field.id, row_id=OuterRef("id")
                    )
                )
            )
        elif job.mode in {GenerateAIValuesJob.MODES.ROWS}:
            req_row_ids = job.row_ids
            rows = row_handler.get_rows(model, req_row_ids)
        else:
            raise ValueError(f"Unknown mode {job.mode} for GenerateAIValuesJob")

        if job.only_empty:
            rows = self._filter_empty_values(rows, ai_field)

        progress_builder = progress.create_child_builder(
            represents_progress=progress.total
        )

        rows_progress = ChildProgressBuilder.build(progress_builder, rows.count())
        field_accepts_results = True

        def on_progress(value_update: AIValueUpdate):
            """
            Called when a row has been processed, and a result from AI model has been
            retrieved.

            This is called from AIValueGenerator, to inform that a row has been
            processed, and there's a specific result of that processing. If the value
            is an exception, that means the processing ended with an error.

            :param result: AIValueResult object with the row, result and timing
            information.
            """

            from baserow_premium.fields.tasks import (
                _schedule_generate_ai_value_generation,
            )

            nonlocal field_accepts_results

            rows_progress.increment()
            if not field_accepts_results:
                return
            row = value_update.row
            start_at = value_update.start_at

            if isinstance(value_update.result, Exception):
                rows_ai_values_generation_error.send(
                    self,
                    user=user,
                    rows=[row],
                    field=ai_field,
                    table=table,
                    error_message=get_user_friendly_error_message(value_update.result),
                )
                return

            if job.is_auto_update:
                deleted_count, _ = AIFieldScheduledUpdate.objects.filter(
                    field_id=ai_field.id, row_id=row.id, updated_on__lte=start_at
                ).delete()
                # The scheduled update was removed or updated after the job
                # started, so we skip updating this row with an already outdated
                # value, and we renschedule generation for it.
                if deleted_count == 0:
                    _schedule_generate_ai_value_generation(field_id=ai_field.id)
                    return

            try:
                field_accepts_results = AIFieldHandler.update_generated_value(
                    user,
                    ai_field,
                    row.id,
                    value_update.result,
                    model=model,
                    view=view,
                )
                if not field_accepts_results:
                    generator.stop_scheduling_rows()
            except RowDoesNotExist:
                # The row was trahsed during the generation and we cannot update
                # it, so we skip it.
                return

        # The AI usage is attributed to the job, so that it can be shown per run.
        generator = AIValueGenerator(
            user,
            ai_field,
            self,
            on_progress,
            usage_reference=(GENERATE_AI_VALUES_JOB_USAGE_REFERENCE, job.id),
        )
        generator.process(rows.order_by("id"))


class AIValueGenerator:
    """
    AIValueGenerator encapsulates AI field value generation process. It needs user and
    field context to work, but also utilizes Job object as a sender for generation
    error signal, and Progress object to mark the progress of processing.

    Internally, this schedules processing of each row on a thread pool shared by
    every generation in the process. Because we use threads, a general rule is to run all code that needs a database connection in
    the same, one (main) thread. The code that issues http requests to the model,
    should be run in a separate thread.

    After a completion of processing, the result will be send back to the main thread
    with a queue, and processed.
    """

    def __init__(
        self,
        user: AbstractUser,
        ai_field: AIField,
        signal_sender: GenerateAIValuesJob | Any | None = None,
        on_progress: Callable[[AIValueUpdate], None] | None = None,
        usage_reference: tuple[str, Any] | None = None,
    ):
        self.user = user

        self.ai_field = ai_field
        self.table = table = ai_field.table
        self.model = table.get_model()
        self.signal_sender = signal_sender
        self.usage_reference = usage_reference
        self.workspace = table.database.workspace
        # Rows are generated on worker threads, so resolve the provider state
        # once here rather than letting every row resolve it again.
        self.ai_provider_state = get_ai_provider_state(self.workspace)
        self.max_concurrency = self.ai_field.ai_max_concurrent_generations

        # A counter of processed rows. This doesn't include rows being still processed.
        self.finished = 0

        # The futures of the rows being processed, None for a row that never got one.
        self.in_process: dict[int, Future | None] = {}

        # A marker to know if we should schedule more rows. This can be set to `False`
        # in two cases: when rows iterator finishes, and when there's an error and
        # we don't want to continue.
        self.generate_more_rows = True

        # The rows are loaded after this moment, so a result can miss any later change.
        self.started_at = datetime.now(tz=timezone.utc)

        # A queue of results
        self.results_queue = Queue(self.max_concurrency)

        # Marker to keep track if any errors ocurred during the process.
        self.error_msg = None
        # The first refusal of a row, which is raised instead of a generic error.
        self.refusal = None

        # Whether every error came from the provider, like an invalid key or no
        # credits left, rather than from Baserow.
        self.only_provider_errors = True

        self.row_handler = RowHandler()
        self.on_progress = on_progress

        self.prepare()

    def prepare(self):
        """
        Validates that the AI field's model configuration is still valid
        before processing begins. Sends an error signal and re-raises if the
        model is no longer available. Then lets the AI usage receivers prepare
        for the requests of the workers.
        """

        try:
            AIFieldHandler.get_valid_model_type_or_raise(
                self.ai_field, self.ai_provider_state
            )
        except ModelDoesNotBelongToType as exc:
            rows_ai_values_generation_error.send(
                self.signal_sender,
                user=self.user,
                rows=[],
                field=self.ai_field,
                table=self.ai_field.table,
                error_message=get_user_friendly_error_message(exc),
            )
            raise exc

        # The rows are generated on worker threads that must not query the
        # database, so the usage receivers load what they need here.
        notify_ai_usage_preparing(self.workspace, AI_FIELD_USAGE_FEATURE)

    def generate_value_for(
        self, row: GeneratedTableModel, prompt: str, deadline: float | None = None
    ):
        """
        Runs value generation for a single row using AI model.

        This runs the prompt on a model for the row, without querying the database.
        This method doesn't return any value. Instead, the result, or any error
        that will happen during the processing, will be put on a results queue.

        :param row: A row to generate value for.
        :param prompt: The prompt that was resolved for the row.
        :param deadline: The monotonic deadline of the task that generates the value.
        """

        try:
            # Runs on a worker thread, see `prepare`.
            with use_task_deadline(deadline), ai_usage_context(database_allowed=False):
                result = AIFieldHandler.generate_value_with_ai(
                    self.ai_field,
                    row,
                    self.ai_provider_state,
                    usage_reference=self.usage_reference,
                    prompt=prompt,
                )
        except AIUsageLimitExceeded as exc:
            # A refusal by a plugin isn't a failure, so it's not logged with a
            # stack trace.
            result = exc
        except Exception as exc:
            if deadline is not None and time.monotonic() >= deadline:
                logger.info(f"Value generation for row {row.id} ran out of time.")
            else:
                logger.exception(f"Value generation for row {row.id} failed: {exc}")
            result = exc

        self.put_result(row, result)

    def put_result(self, row: GeneratedTableModel, result: Any | Exception):
        """
        Puts the result of a row on the results queue. This never has to wait for a
        free slot, because the queue has one for every row in process.

        :param row: The row the result belongs to.
        :param result: The generated value, or the error that occurred.
        """

        end = datetime.now(tz=timezone.utc)
        self.results_queue.put(
            AIValueUpdate(row, result, self.started_at, end),
            block=True,
        )

    def handle_error(self, error_message: str, from_provider: bool = False):
        """
        Error handling routine, if an error occurred during getting AI model response
        for a row.

        If an error occurs, this will stop processing any pending rows and will notify
        the frontend on a first occurrence of an error.

        :param error_message: The exception message to log and send with the signal.
        :param from_provider: Whether the provider was at fault, see `is_provider_fault`.
        """

        self.stop_scheduling_rows()
        self.error_msg = error_message
        self.only_provider_errors = self.only_provider_errors and from_provider

    def raise_if_error(self):
        """
        Checks if there was any error during the processing of rows with the AI model,
        and raises GenerativeAIPromptError exception, or the first refusal: the
        AIUsageLimitExceeded of a row, or the PermissionException,
        AIFieldReadOnlyError or ViewDoesNotExist that stopped writing a row's value.

        This should be called at the end of processing, to inform the caller that
        there was an error.

        :raises AIUsageLimitExceeded: When a row was refused by a plugin.
        :raises PermissionException: When the user may no longer write the values.
        :raises AIFieldReadOnlyError: When the field became read only.
        :raises ViewDoesNotExist: When the view was trashed or became inaccessible.
        :raises AIFieldProviderError: When the provider was at fault for every error.
        :raises GenerativeAIPromptError: When any other error occurred.
        """

        if self.refusal is not None:
            raise self.refusal
        if self.error_msg:
            if self.only_provider_errors:
                raise AIFieldProviderError(self.error_msg)
            raise GenerativeAIPromptError(self.error_msg)

    def process(self, rows: QuerySet[GeneratedTableModel]):
        """
        Generate AI model value for selected rows in parallel.

        This will call the AI model generator for several rows at once, on the
        process-wide pool of BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS threads.

        When there an error occurs during the processing in a worker thread, it won't
        be propagated immediately. Instead, it's pushed to the queue and handled as a
        result for a specific row, but also an internal flag, that informs about the
        error, is set. No new rows should be scheduled after an error is received, but
        the loop will wait for already scheduled threads to finish. Because the flag
        is set, we can raise an appropriate exception at the end to inform the caller
        about the error.

        :param rows: An iterable of rows to generate values for.
        :return:
        :raise GenerativeAIPromptError: Raised at the end of processing, when at least
        one row failed.
        """

        try:
            self._process_rows(iter(rows.iterator(chunk_size=200)))
        finally:
            for future in self.in_process.values():
                if future is not None:
                    future.cancel()
        self.raise_if_error()

    def _process_rows(self, rows_iter):
        while not self.is_finished():
            task_checkpoint()
            try:
                while self.can_schedule_next():
                    self.schedule_next_row(rows_iter, _generation_executor)
            except StopIteration:
                self.stop_scheduling_rows()

            if not self.in_process:
                break
            try:
                processed = self.results_queue.get(timeout=0.01)
            except Empty:
                continue

            task_checkpoint()
            try:
                self.handle_result(processed)
            except (SoftTimeLimitExceeded, TimeLimitExceeded):
                raise
            except Exception as e:
                logger.opt(exception=e).error(f"Error when handing result: {e}")
                self.stop_scheduling_rows()

    def stop_scheduling_rows(self):
        """
        Sets internal flag to stop producing and scheduling new rows to process.
        """

        self.generate_more_rows = False

    def can_schedule_next(self) -> bool:
        """
        Returns True, if there's a free slot to process.
        """

        return self.generate_more_rows and len(self.in_process) < self.max_concurrency

    def is_finished(self) -> bool:
        """
        Returns true, if there's no rows left to process.
        """

        return not len(self.in_process) and not self.generate_more_rows

    def handle_result(self, result: AIValueUpdate):
        """
        An entry point to handle the result value for a row. The result may be an
        error or a correct result, so, depending on its type, it will be handled
        differently.

        This will update a local state and pass the result to a callback, so the caller
        can decide how to handle the result.

        :param result: An AIValueResult object with the result.
        """

        if isinstance(result.result, Exception):
            exc = result.result
            if isinstance(exc, AIUsageLimitExceeded) and self.refusal is None:
                self.refusal = exc
            self.handle_error(str(exc), from_provider=is_provider_fault(exc))

        self.finished += 1
        del self.in_process[result.row.id]
        if self.on_progress:
            try:
                self.on_progress(result)
            except (SoftTimeLimitExceeded, TimeLimitExceeded):
                raise
            except (
                PermissionException,
                AIFieldReadOnlyError,
                ViewDoesNotExist,
            ) as exc:
                if self.refusal is None:
                    self.refusal = exc
                self.handle_error(str(exc))
            except Exception as exc:
                self.handle_error(str(exc))

    def schedule_next_row(self, rows_iter: Iterator, executor: Executor):
        """
        Resolves the prompt of the next row and adds the row to the work queue. If
        that fails, or if the prompt is empty, the row gets its result right away.

        :raises SoftTimeLimitExceeded: If the job runs out of time meanwhile.
        :raises TimeLimitExceeded: If the job reaches its hard limit meanwhile.
        """

        row = next(rows_iter)
        self.in_process[row.id] = None
        try:
            try:
                prompt = AIFieldHandler.resolve_prompt(self.ai_field, row)
            except AIFieldEmptyPromptError:
                # Preserve the existing value.
                self.put_result(row, getattr(row, self.ai_field.db_column, None))
            else:
                self.in_process[row.id] = executor.submit(
                    self.generate_value_for, row, prompt, task_checkpoint()
                )
        except (SoftTimeLimitExceeded, TimeLimitExceeded):
            raise
        except Exception as exc:
            logger.exception(f"Value generation for row {row.id} failed: {exc}")
            self.put_result(row, exc)
