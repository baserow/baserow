from enum import StrEnum

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import UniqueConstraint

from baserow.contrib.database.fields.models import Field
from baserow.core.formula.field import FormulaField as ModelFormulaField
from baserow.core.jobs.mixins import JobWithUndoRedoIds, JobWithUserIpAddress
from baserow.core.jobs.models import Job
from baserow.core.mixins import BigAutoFieldMixin
from baserow.core.registry import InstanceTypeDoesNotExist

from .ai_field_output_types import TextAIFieldOutputType
from .registries import ai_field_output_registry
from .validation import get_ai_field_error

User = get_user_model()


class AIField(Field):
    # Together these form the field's logical AI model selection. The effective
    # provider configuration is resolved for the field's workspace at runtime.
    ai_generative_ai_type = models.CharField(max_length=32, null=True)
    ai_generative_ai_model = models.CharField(max_length=128, null=True)
    ai_output_type = models.CharField(
        max_length=32,
        db_default=TextAIFieldOutputType.type,
        default=TextAIFieldOutputType.type,
    )
    ai_temperature = models.FloatField(null=True)
    ai_prompt = ModelFormulaField(default="")
    ai_file_field = models.ForeignKey(
        Field, null=True, on_delete=models.SET_NULL, related_name="ai_field"
    )
    ai_auto_update = models.BooleanField(
        default=False,
        db_default=False,
        help_text="If set, and the prompt refers other fields, a change on those fields will trigger a recalculation of this field.",
    )
    ai_auto_update_user = models.ForeignKey(
        User,
        null=True,
        on_delete=models.SET_NULL,
        help_text="The user on whose behalf the field is auto-updated.",
    )
    # Named like the `LongTextField` column so the delegated long text logic reads it.
    long_text_enable_rich_text = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Enable rich text formatting for the text output.",
    )

    def __getattr__(self, name):
        """
        When a property is called on the field object, it tries to return the default
        value of the field object related to the `ai_output_type` `model_class`. This
        will make it more compatible with the check functions like `check_can_group_by`.

        Without such a default, the original error is raised. Django needs the
        `RelatedObjectDoesNotExist` of an empty one-to-one relation when prefetching.
        """

        # Loading a deferred `ai_output_type` looks these up, which would recurse here.
        if name.startswith("_"):
            return super().__getattribute__(name)

        try:
            ai_output_type = ai_field_output_registry.get(self.ai_output_type)
            output_field = ai_output_type.baserow_field_type.model_class
            return output_field._meta.get_field(name).default
        except (FieldDoesNotExist, AttributeError, InstanceTypeDoesNotExist):
            return super().__getattribute__(name)

    @property
    def ai_max_concurrent_generations(self) -> int:
        """
        Returns a number of max concurrent workers to be used with the model.
        """

        return settings.BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS

    @property
    def error(self):
        # Computed (not stored) configuration error so the field header can show
        # it and generation can be blocked. Recomputed whenever serialized.
        return get_ai_field_error(self)


class GenerateAIValuesJob(JobWithUserIpAddress, JobWithUndoRedoIds, Job):
    class MODES(StrEnum):
        ROWS = "rows"
        VIEW = "view"
        TABLE = "table"
        AUTO_UPDATE = "auto_update"

    field = models.ForeignKey(
        Field,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The AI field to generate values for.",
    )
    row_ids = ArrayField(
        models.IntegerField(),
        null=True,
        help_text="If provided, the row IDs to generate AI values for.",
    )
    view_id = models.IntegerField(
        null=True, help_text="If provided, the view ID to generate AI values for."
    )
    only_empty = models.BooleanField(
        default=False, help_text="Whether to only generate values for empty cells."
    )
    is_auto_update = models.BooleanField(
        null=True,
        db_default=False,
        default=False,
        help_text="If set, the job has been scheduled as a result of AI field auto-update.",
    )

    # TODO: no longer needed. Remove in a feature release
    user_websocket_id = models.CharField(
        max_length=36,
        null=True,
        help_text="The user websocket uuid needed to manage signals sent correctly.",
    )

    @property
    def mode(self) -> MODES:
        if self.is_auto_update:
            return self.MODES.AUTO_UPDATE
        elif self.row_ids is not None:
            return self.MODES.ROWS
        elif self.view_id is not None:
            return self.MODES.VIEW
        else:  # Without filters, generate the values for the whole table
            return self.MODES.TABLE


class AIFieldScheduledUpdate(BigAutoFieldMixin, models.Model):
    """
    Stores information about scheduled AI field updates.

    Part of debouncing infrastructure.
    """

    field_id = models.IntegerField(help_text="The ID of the field to update.")
    row_id = models.IntegerField(help_text="Row ID to update")
    updated_on = models.DateTimeField(
        help_text="The time this update was last modified."
    )

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=["field_id", "row_id"], name="ai_field_id_row_id_uniq"
            )
        ]
        indexes = [
            # speeds up filtering of old values
            models.Index(
                name="ai_field_updated_on_idx",
                fields=["field_id", "-updated_on"],
            )
        ]
