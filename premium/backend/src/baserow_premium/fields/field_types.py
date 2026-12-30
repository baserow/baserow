from collections import defaultdict
from typing import TYPE_CHECKING, Any, List, Optional

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Expression, F
from django.utils.functional import lazy

from rest_framework import serializers

from baserow.api.generative_ai.errors import (
    ERROR_GENERATIVE_AI_DOES_NOT_EXIST,
    ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE,
)
from baserow.contrib.database.api.fields.errors import (
    ERROR_FIELD_DOES_NOT_EXIST,
    ERROR_INCOMPATIBLE_FIELD,
)
from baserow.contrib.database.fields.dependencies.handler import (
    FieldDependencyHandler,
)
from baserow.contrib.database.fields.dependencies.models import FieldDependency
from baserow.contrib.database.fields.dependencies.types import FieldDependencies
from baserow.contrib.database.fields.dependencies.update_collector import (
    DependencyContext,
    FieldUpdateCollector,
)
from baserow.contrib.database.fields.exceptions import (
    FieldDoesNotExist,
    IncompatibleField,
)
from baserow.contrib.database.fields.field_cache import FieldCache
from baserow.contrib.database.fields.field_types import (
    CollationSortMixin,
    LongTextFieldType,
    SelectOptionBaseFieldType,
)
from baserow.contrib.database.fields.models import Field, FileField, LinkRowField
from baserow.contrib.database.fields.registries import FieldType, field_type_registry
from baserow.contrib.database.fields.rich_text_utils import (
    escape_user_file_references,
)
from baserow.contrib.database.formula import BaserowFormulaType
from baserow.core.formula.parser.exceptions import BaserowFormulaException
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.generative_ai.exceptions import (
    GenerativeAITypeDoesNotExist,
    ModelDoesNotBelongToType,
)
from baserow.core.generative_ai.registries import generative_ai_model_type_registry
from baserow.core.utils import grouper
from baserow_premium.api.fields.exceptions import (
    ERROR_GENERATIVE_AI_DOES_NOT_SUPPORT_FILE_FIELD,
)
from baserow_premium.fields.exceptions import GenerativeAITypeDoesNotSupportFileField
from baserow_premium.fields.tasks import schedule_ai_field_generation
from baserow_premium.license.features import PREMIUM
from baserow_premium.license.handler import LicenseHandler

from .ai_field_output_types import TextAIFieldOutputType
from .models import AIField
from .registries import ai_field_output_registry
from .visitors import extract_field_id_dependencies, replace_field_id_references

User = get_user_model()

if TYPE_CHECKING:
    from zipfile import ZipFile

    from django.contrib.auth.models import AbstractUser
    from django.core.files.storage import Storage
    from django.db.backends.base.base import BaseDatabaseWrapper

    from baserow.contrib.database.fields.registries import StartingRowType
    from baserow.contrib.database.table.models import GeneratedTableModel


class AIFieldType(CollationSortMixin, SelectOptionBaseFieldType):
    """
    The AI field can automatically query a generative AI model based on the provided
    prompt. It's possible to reference other fields to generate a unique output.
    """

    type = "ai"
    model_class = AIField
    can_be_in_form_view = False
    keep_data_on_duplication = True
    allowed_fields = SelectOptionBaseFieldType.allowed_fields + [
        "ai_generative_ai_type",
        "ai_generative_ai_model",
        "ai_output_type",
        "ai_temperature",
        "ai_prompt",
        "ai_file_field_id",
        "ai_auto_update",
        "ai_auto_update_user_id",
        "long_text_enable_rich_text",
    ]
    serializer_field_names = SelectOptionBaseFieldType.allowed_fields + [
        "ai_generative_ai_type",
        "ai_generative_ai_model",
        "ai_output_type",
        "ai_temperature",
        "ai_prompt",
        "ai_file_field_id",
        "ai_auto_update",
        "long_text_enable_rich_text",
        "error",
    ]
    # Anonymous visitors only get what's needed to format the output, never the
    # prompt nor the model.
    public_serializer_field_names = [
        "select_options",
        "ai_output_type",
        "long_text_enable_rich_text",
    ]
    serializer_field_overrides = {
        "ai_output_type": serializers.ChoiceField(
            required=False,
            choices=lazy(ai_field_output_registry.get_types, list)(),
            help_text="The desired output type of the field. It will try to force the "
            "response of the prompt to match it.",
        ),
        "ai_temperature": serializers.FloatField(
            required=False,
            allow_null=True,
            min_value=0,
            max_value=2,
            help_text="Between 0 and 2, adjusts response randomness—lower values yield "
            "focused answers, while higher values increase creativity.",
        ),
        "ai_prompt": FormulaSerializerField(
            help_text="The prompt that must run for each row. Must be an formula.",
            required=False,
        ),
        "ai_file_field_id": serializers.IntegerField(
            min_value=1,
            help_text="File field that will be used as a knowledge base for the AI model.",
            required=False,
            allow_null=True,
            default=None,
        ),
        "ai_auto_update": serializers.BooleanField(
            default=False,
            required=False,
            allow_null=True,
            help_text="If set, AI field will be recalculated if a value of a "
            "referenced field has been changed.",
        ),
        "error": serializers.CharField(
            required=False,
            read_only=True,
            allow_null=True,
            help_text=(
                "The error message if the field's prompt or model configuration "
                "is invalid, else null."
            ),
        ),
        **SelectOptionBaseFieldType.serializer_field_overrides,
    }
    api_exceptions_map = {
        GenerativeAITypeDoesNotExist: ERROR_GENERATIVE_AI_DOES_NOT_EXIST,
        ModelDoesNotBelongToType: ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE,
        GenerativeAITypeDoesNotSupportFileField: ERROR_GENERATIVE_AI_DOES_NOT_SUPPORT_FILE_FIELD,
        IntegrityError: ERROR_FIELD_DOES_NOT_EXIST,
        FieldDoesNotExist: ERROR_FIELD_DOES_NOT_EXIST,
        IncompatibleField: ERROR_INCOMPATIBLE_FIELD,
    }
    can_get_unique_values = True
    can_have_select_options = True

    def get_internal_value_from_db(
        self, row: "GeneratedTableModel", field_name: str
    ) -> Any:
        field_object = row.get_field_object(field_name)
        baserow_field_type = self.get_baserow_field_type(field_object["field"])
        return baserow_field_type.get_internal_value_from_db(row, field_name)

    def get_baserow_field_type(self, instance):
        return self._get_output_baserow_field_type(instance.ai_output_type)

    def _get_output_baserow_field_type(self, ai_output_type: str) -> FieldType:
        output_type = ai_field_output_registry.get(ai_output_type)
        return field_type_registry.get_by_type(output_type.baserow_field_type)

    def can_be_primary_field(self, field_or_values: Field | dict) -> bool:
        if isinstance(field_or_values, dict):
            ai_output_type = field_or_values.get(
                "ai_output_type", AIField._meta.get_field("ai_output_type").default
            )
        else:
            ai_output_type = field_or_values.ai_output_type
        output_field_type = self._get_output_baserow_field_type(ai_output_type)
        return output_field_type.can_be_primary_field(field_or_values)

    def get_serializer_field(self, instance, **kwargs):
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.get_serializer_field(instance, **kwargs)

    def get_response_serializer_field(self, instance, **kwargs):
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.get_response_serializer_field(instance, **kwargs)

    def get_model_field(self, instance, **kwargs):
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.get_model_field(instance, **kwargs)

    def get_serializer_help_text(self, instance):
        return (
            "Holds a value that is generated by a generative AI model using a "
            "dynamic prompt."
        )

    def random_value(self, instance, fake, cache):
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.random_value(instance, fake, cache)

    def to_baserow_formula_type(self, field) -> BaserowFormulaType:
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.to_baserow_formula_type(field)

    def get_value_for_filter(self, row: "GeneratedTableModel", field: Field) -> any:
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_value_for_filter(row, field)

    def get_alter_column_prepare_old_value(self, connection, from_field, to_field):
        baserow_field_type = self.get_baserow_field_type(from_field)
        return baserow_field_type.get_alter_column_prepare_old_value(
            connection, from_field, to_field
        )

    def get_alter_column_prepare_new_value(self, connection, from_field, to_field):
        baserow_field_type = self.get_baserow_field_type(to_field)
        return baserow_field_type.get_alter_column_prepare_new_value(
            connection, from_field, to_field
        )

    def contains_query(self, field_name, value, model_field, field):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.contains_query(field_name, value, model_field, field)

    def starts_with_query(self, field_name, value, model_field, field):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.starts_with_query(
            field_name, value, model_field, field
        )

    def parse_filter_value(self, field, model_field, value):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.parse_filter_value(field, model_field, value)

    def get_compatible_filter_field_type(self, field):
        """
        For AI fields, return the underlying core field type used for filtering.
        """

        ai_field_instance = field.specific if hasattr(field, "specific") else field
        return self.get_baserow_field_type(ai_field_instance)

    def contains_word_query(self, field_name, value, model_field, field):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.contains_word_query(
            field_name, value, model_field, field
        )

    def check_can_order_by(self, field: Field, sort_type: str) -> bool:
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.check_can_order_by(field, sort_type)

    def check_can_group_by(self, field: Field, sort_type: str) -> bool:
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.check_can_group_by(field, sort_type)

    def get_search_expression(self, field: Field, queryset):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_search_expression(field, queryset)

    def is_searchable(self, field):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.is_searchable(field)

    def enhance_queryset(self, queryset, field, name, **kwargs):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.enhance_queryset(queryset, field, name)

    def get_sortable_column_expression(
        self,
        field: Field,
        field_name: str,
        sort_type: str,
    ) -> Expression | F:
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_sortable_column_expression(
            field, field_name, sort_type
        )

    def get_order(
        self, field, field_name, order_direction, sort_type, table_model=None
    ):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_order(
            field, field_name, order_direction, sort_type, table_model=table_model
        )

    def serialize_to_input_value(self, field, value):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.serialize_to_input_value(field, value)

    def valid_for_bulk_update(self, field):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.valid_for_bulk_update(field)

    def resolve_values_of_fields(
        self, values_by_field: list[tuple[AIField, dict[Any, Any]]]
    ) -> None:
        # Only a choice output holds select options, a text output keeps its text.
        by_baserow_field_type = defaultdict(list)
        for field, values_by_row in values_by_field:
            by_baserow_field_type[self.get_baserow_field_type(field)].append(
                (field, values_by_row)
            )
        for baserow_field_type, items in by_baserow_field_type.items():
            baserow_field_type.resolve_values_of_fields(items)

    def prepare_value_for_db(self, instance: AIField, value: Any) -> Any:
        output_type = ai_field_output_registry.get(instance.ai_output_type)
        value = output_type.sanitize_value(instance, value)
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.prepare_value_for_db(instance, value)

    def prepare_value_for_db_in_bulk(
        self,
        instance: AIField,
        values_by_row: dict[int, Any],
        continue_on_error: bool = False,
    ) -> dict[int, Any]:
        output_type = ai_field_output_registry.get(instance.ai_output_type)
        values_by_row = {
            row_index: output_type.sanitize_value(instance, value)
            for row_index, value in values_by_row.items()
        }
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.prepare_value_for_db_in_bulk(
            instance, values_by_row, continue_on_error
        )

    def get_group_by_serializer_field(self, field, **kwargs):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_group_by_serializer_field(field, **kwargs)

    def get_group_by_field_unique_value(self, field, field_name, value):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_group_by_field_unique_value(
            field, field_name, value
        )

    def get_group_by_field_filters_and_annotations(
        self, field, field_name, base_queryset, value, cte, rows
    ):
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.get_group_by_field_filters_and_annotations(
            field, field_name, base_queryset, value, cte, rows
        )

    def get_formula_reference_to_model_field(
        self, model_field, db_column, already_in_subquery
    ):
        instance = model_field.model.get_field_object(
            model_field.name, include_trash=True
        )["field"]
        baserow_field_type = self.get_baserow_field_type(instance)
        return baserow_field_type.get_formula_reference_to_model_field(
            model_field, db_column, already_in_subquery
        )

    def get_export_serialized_value(
        self,
        row,
        field_name,
        cache,
        files_zip=None,
        storage=None,
    ):
        field_object = row.get_field_object(field_name)
        baserow_field_type = self.get_baserow_field_type(field_object["field"])
        return baserow_field_type.get_export_serialized_value(
            row, field_name, cache, files_zip, storage
        )

    def set_import_serialized_value(
        self,
        row: "GeneratedTableModel",
        field_name: str,
        value: Any,
        id_mapping: dict[str, Any],
        cache: dict[str, Any],
        files_zip: Optional["ZipFile"] = None,
        storage: Optional["Storage"] = None,
    ) -> None:
        field = row.get_field_object(field_name)["field"]
        if field.long_text_enable_rich_text:
            # Images are dropped, not uploaded, since a rich AI value never embeds one.
            content = value.get("content", "") if isinstance(value, dict) else value
            output_type = ai_field_output_registry.get(field.ai_output_type)
            value = output_type.sanitize_value(field, content)
        baserow_field_type = self.get_baserow_field_type(field)
        return baserow_field_type.set_import_serialized_value(
            row, field_name, value, id_mapping, cache, files_zip, storage
        )

    def get_export_value(self, value, field_object, rich_value=False):
        baserow_field_type = self.get_baserow_field_type(field_object["field"])
        return baserow_field_type.get_export_value(value, field_object, rich_value)

    def get_human_readable_value(self, value, field_object):
        baserow_field_type = self.get_baserow_field_type(field_object["field"])
        return baserow_field_type.get_human_readable_value(value, field_object)

    def _validate_field_kwargs(
        self,
        ai_output_type,
        ai_type,
        model_type,
        ai_file_field_id,
        workspace=None,
        table=None,
    ):
        ai_field_output_registry.get(ai_output_type)
        if ai_type is not None:
            ai_type = generative_ai_model_type_registry.get(ai_type)
            from baserow.core.ai_provider.constants import (
                AI_PROVIDER_FEATURE_AI_FIELDS,
            )

            models = ai_type.get_enabled_models_for_feature(
                AI_PROVIDER_FEATURE_AI_FIELDS, workspace=workspace
            )
            if model_type not in models:
                raise ModelDoesNotBelongToType(model_name=model_type)
        if ai_file_field_id is not None and not ai_type.supports_files:
            raise GenerativeAITypeDoesNotSupportFileField()
        if ai_file_field_id is not None and table is not None:
            self._validate_ai_file_field(ai_file_field_id, table)

    def _validate_ai_file_field(self, ai_file_field_id, table):
        """
        Ensures the referenced file field exists in the same table and is a file
        field. This also rejects an AI field pointing at itself, which would
        otherwise create a self-dependency and an unbounded recursive query.

        :param ai_file_field_id: The id of the field the AI field wants to use.
        :param table: The table the AI field belongs to.
        :raises FieldDoesNotExist: If no such field exists in the table.
        :raises IncompatibleField: If the field is not a file field.
        """

        if not Field.objects.filter(id=ai_file_field_id, table=table).exists():
            raise FieldDoesNotExist(
                f"The field with id {ai_file_field_id} does not exist in table "
                f"{table.id}."
            )
        if not FileField.objects.filter(id=ai_file_field_id, table=table).exists():
            raise IncompatibleField(
                f"The field with id {ai_file_field_id} is not a file field."
            )

    def get_field_dependencies(
        self, field_instance: AIField, field_cache: "FieldCache"
    ) -> FieldDependencies:
        try:
            field_ids = set(
                extract_field_id_dependencies(field_instance.ai_prompt["formula"])
            )
        except BaserowFormulaException:
            # An unparseable prompt (e.g. from an import) is surfaced via the
            # field's `error`; it simply has no field dependencies.
            field_ids = set()
        if field_instance.ai_file_field_id is not None:
            field_ids.add(field_instance.ai_file_field_id)
        # A field can never depend on itself. This would create a cycle in the
        # dependency graph, which makes the recursive dependants query run away.
        field_ids.discard(field_instance.id)
        # Scoped to the field's table, matching `get_ai_prompt_error`; a prompt
        # can only reference fields in the same table.
        existing_field_ids = set(
            Field.objects.filter(
                id__in=field_ids, table_id=field_instance.table_id
            ).values_list("id", flat=True)
        )
        # A trashed referenced field is declared as a broken reference (by name,
        # like formula fields) so the edge survives and restoring the field
        # re-links it and re-reports this field's error to the client.
        trashed_names = Field.objects_and_trash.filter(
            id__in=field_ids - existing_field_ids,
            table_id=field_instance.table_id,
            trashed=True,
        ).values_list("name", flat=True)
        return [
            FieldDependency(
                dependency_id=field_id,
                dependant=field_instance,
                via=None,
            )
            for field_id in field_ids
            if field_id in existing_field_ids
        ] + [
            FieldDependency(
                broken_reference_field_name=name,
                dependant=field_instance,
                via=None,
            )
            for name in trashed_names
        ]

    def field_dependency_updated(
        self,
        field,
        updated_field,
        updated_old_field,
        update_collector,
        field_cache,
        via_path_to_starting_table=None,
    ):
        # When a referenced field is created, updated, deleted or restored, the
        # prompt's validity (and thus the computed `error`) can change. Mark the
        # field as changed so it is re-serialized and pushed to the client,
        # without touching its stored cell values (a None update statement is
        # the collector's "changed without a cell update"). Not
        # `add_field_which_has_changed`: that only reports via the
        # additional-signals path, which skips the starting table, and the AI
        # field usually lives in the same table as the changed dependency.
        # (`field_dependency_created` and `field_dependency_deleted` both
        # delegate here in the base type.)
        update_collector.add_field_with_pending_update_statement(
            field, None, via_path_to_starting_table
        )
        super().field_dependency_updated(
            field,
            updated_field,
            updated_old_field,
            update_collector,
            field_cache,
            via_path_to_starting_table,
        )

    def _handle_dependent_rows_change(
        self,
        field: AIField,
        starting_row: "StartingRowType",
    ):
        """
        Schedules the recalculation of the AI field for the rows that depend on the
        starting row via field dependencies.
        """

        if not field.ai_auto_update:
            return

        try:
            user = field.ai_auto_update_user
        except (
            User.DoesNotExist
        ):  # If the field comes from the cache might contains stale data
            user = None
        # The user than enabled the auto update is no longer available. Let's disable
        # the auto_update To avoid this from being called over and over again.
        # TODO: send a notification to the workspace admins?
        workspace = field.table.database.workspace
        if not user or not LicenseHandler.user_has_feature(PREMIUM, user, workspace):
            field.ai_auto_update = False
            field.ai_auto_update_user = None
            field.save()
            return

        if isinstance(starting_row, list):
            row_ids = [row.id for row in starting_row]
        else:
            row_ids = [starting_row.id]

        transaction.on_commit(
            lambda: schedule_ai_field_generation.delay(
                field_id=field.id, row_ids=row_ids
            )
        )

    def row_of_dependency_deleted(
        self,
        field: Field,
        starting_row: "StartingRowType",
        update_collector: "FieldUpdateCollector",
        field_cache: "FieldCache",
        via_path_to_starting_table: Optional[List[LinkRowField]],
        dependency_context: "DependencyContext",
    ):
        # no need to process deletion for AI field, so we just do a noop.
        return

    def row_of_dependency_created(
        self,
        field: AIField,
        starting_row: "StartingRowType",
        update_collector: "FieldUpdateCollector",
        field_cache: "FieldCache",
        via_path_to_starting_table: Optional[List[LinkRowField]],
        dependency_context: DependencyContext,
    ):
        if dependency_context.depth == 0:
            self._handle_dependent_rows_change(field, starting_row)

    def row_of_dependency_updated(
        self,
        field: AIField,
        starting_row: "StartingRowType",
        update_collector: "FieldUpdateCollector",
        field_cache: "FieldCache",
        via_path_to_starting_table: List["LinkRowField"],
        dependency_context: DependencyContext,
    ):
        # For AI fields, a dependency depth higher than 0 means another AI field is
        # involved, but we need to wait for that field to finish updating before we can
        # recalculate this one.
        # Note: empty dependency_context is used when
        if dependency_context.depth == 0:
            self._handle_dependent_rows_change(field, starting_row)

    def before_create(
        self, table, primary, allowed_field_values, order, user, field_kwargs
    ):
        ai_output_type = field_kwargs.get(
            "ai_output_type", AIField._meta.get_field("ai_output_type").default
        )
        ai_type = field_kwargs.get("ai_generative_ai_type", None)
        model_type = field_kwargs.get("ai_generative_ai_model", None)
        ai_file_field_id = field_kwargs.get("ai_file_field_id", None)
        workspace = table.database.workspace
        self._validate_field_kwargs(
            ai_output_type,
            ai_type,
            model_type,
            ai_file_field_id,
            workspace=workspace,
            table=table,
        )
        if allowed_field_values.get("ai_auto_update"):
            allowed_field_values["ai_auto_update_user_id"] = user.id if user else None
        if ai_output_type != TextAIFieldOutputType.type:
            allowed_field_values["long_text_enable_rich_text"] = False

        return super().before_create(
            table, primary, allowed_field_values, order, user, field_kwargs
        )

    def before_update(self, from_field, to_field_values, user, field_kwargs):
        update_field = None
        if isinstance(from_field, AIField):
            update_field = from_field

        ai_output_type = (
            field_kwargs.get("ai_output_type", None)
            or getattr(update_field, "ai_output_type", None)
            or AIField._meta.get_field("ai_output_type").default
        )
        ai_type = field_kwargs.get("ai_generative_ai_type", None) or getattr(
            update_field, "ai_generative_ai_type", None
        )
        model_type = field_kwargs.get("ai_generative_ai_model", None) or getattr(
            update_field, "ai_generative_ai_model", None
        )
        try:
            ai_file_field_id = field_kwargs["ai_file_field_id"]
        except KeyError:
            ai_file_field_id = getattr(update_field, "ai_file_field_id", None)
        workspace = from_field.table.database.workspace
        self._validate_field_kwargs(
            ai_output_type,
            ai_type,
            model_type,
            ai_file_field_id,
            workspace=workspace,
            table=from_field.table,
        )

        # Set the auto update user if the auto update is being enabled.
        if to_field_values.get("ai_auto_update") and (
            update_field is None or not update_field.ai_auto_update
        ):
            to_field_values["ai_auto_update_user_id"] = user.id if user else None

        # Cleared, not kept, so switching back to text can't make a primary field rich.
        if ai_output_type != TextAIFieldOutputType.type:
            to_field_values["long_text_enable_rich_text"] = False

        return super().before_update(from_field, to_field_values, user, field_kwargs)

    def get_request_kwargs_to_backup(
        self, field: AIField, kwargs: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Backs up the rich text flag when the update switches the output type away
        from text, because `before_update` clears it without it being in the
        request, so undo would otherwise restore a plain text field.

        :param field: The AI field that is about to be updated.
        :param kwargs: The kwargs of the update request.
        :return: The rich text flag to restore on undo, if this update clears it.
        """

        new_output_type = kwargs.get("ai_output_type") or field.ai_output_type
        if (
            field.long_text_enable_rich_text
            and new_output_type != TextAIFieldOutputType.type
        ):
            return {"long_text_enable_rich_text": True}
        return {}

    def import_serialized(
        self,
        table,
        serialized_values,
        import_export_config,
        id_mapping,
        deferred_fk_update_collector,
    ):
        serialized_values = serialized_values.copy()
        if not import_export_config.is_duplicate:
            serialized_values.pop("ai_auto_update_user_id", None)
            serialized_values["ai_auto_update"] = False

        ai_output_type = (
            serialized_values.get("ai_output_type")
            or AIField._meta.get_field("ai_output_type").default
        )
        if ai_output_type != TextAIFieldOutputType.type or serialized_values.get(
            "primary"
        ):
            serialized_values["long_text_enable_rich_text"] = False

        ai_type = serialized_values.get("ai_generative_ai_type")
        generative_ai_type = None
        if ai_type is not None:
            try:
                generative_ai_type = generative_ai_model_type_registry.get(ai_type)
            except GenerativeAITypeDoesNotExist:
                serialized_values["ai_generative_ai_type"] = None

        ai_file_field_id = serialized_values.get("ai_file_field_id")
        if generative_ai_type is not None and ai_file_field_id is not None:
            if not generative_ai_type.supports_files:
                serialized_values["ai_file_field_id"] = None

        return super().import_serialized(
            table,
            serialized_values,
            import_export_config,
            id_mapping,
            deferred_fk_update_collector,
        )

    def after_import_serialized(
        self,
        field: AIField,
        field_cache,
        id_mapping,
    ):
        save = False
        if field.ai_file_field_id:
            mapped_ai_file_field_id = id_mapping["database_fields"][
                field.ai_file_field_id
            ]
            table_model = field_cache.get_model(field.table)

            try:
                file_field_object = table_model.get_field_object_by_id(
                    mapped_ai_file_field_id
                )
                file_field = file_field_object.get("field")
                field_type = file_field_object.get("type")
            except ValueError:
                file_field = None
                field_type = None

            if field_type and field_type.can_represent_files(file_field):
                field.ai_file_field_id = mapped_ai_file_field_id
            else:
                field.ai_file_field_id = None
            save = True

        if field.ai_prompt:
            try:
                # Assign the whole object, not just the formula string: saving a
                # bare string makes `to_python` re-wrap it as `simple` mode,
                # which turns a raw natural language prompt into an
                # unparseable formula.
                prompt = BaserowFormulaObject.to_formula(field.ai_prompt)
                field.ai_prompt = {
                    **prompt,
                    "formula": replace_field_id_references(
                        prompt, id_mapping["database_fields"]
                    ),
                }
                save = True
            except (KeyError, BaserowFormulaException):
                # KeyError: a referenced field ID isn't in the mapping.
                # BaserowFormulaException: the prompt can't be parsed.
                # In both cases we leave the prompt as-is so the import can still
                # succeed; the broken state is surfaced via the field's `error`.
                pass

        if save:
            field.save()

        FieldDependencyHandler.rebuild_dependencies([field], field_cache)

    def after_update(
        self,
        from_field: Field,
        to_field: AIField,
        from_model: type["GeneratedTableModel"],
        to_model: type["GeneratedTableModel"],
        user: Optional["AbstractUser"],
        connection: "BaseDatabaseWrapper",
        altered_column: bool,
        before: Any,
        to_field_kwargs: dict[str, Any],
    ) -> None:
        """
        Escapes the images in the existing values when the field starts storing rich
        text, because ``prepare_value_for_db`` never saw them.

        :param from_field: The field before the update.
        :param to_field: The updated field.
        :param from_model: The generated model containing only the old field.
        :param to_model: The generated model containing only the new field.
        :param user: The user on whose behalf the change is made.
        :param connection: The connection used to make the schema change.
        :param altered_column: Whether the column has been altered.
        :param before: The value returned by ``before_update``.
        :param to_field_kwargs: The kwargs passed when updating the field.
        """

        super().after_update(
            from_field,
            to_field,
            from_model,
            to_model,
            user,
            connection,
            altered_column,
            before,
            to_field_kwargs,
        )

        was_rich_text = (
            isinstance(from_field, AIField) and from_field.long_text_enable_rich_text
        )
        if was_rich_text or not to_field.long_text_enable_rich_text:
            return

        column = to_field.db_column
        rows = (
            field_type_registry.get_by_type(LongTextFieldType)
            ._rows_with_image_references(to_model, column)
            .values_list("id", column)
            .iterator(chunk_size=100)
        )
        for chunk in grouper(100, rows):
            escaped_rows = []
            for row_id, value in chunk:
                escaped = escape_user_file_references(value)
                if escaped != value:
                    escaped_rows.append(to_model(id=row_id, **{column: escaped}))
            to_model.objects_and_trash.bulk_update(escaped_rows, [column])

    def should_backup_field_data_for_same_type_update(
        self, old_field: AIField, new_field_attrs: dict[str, Any]
    ) -> bool:
        backup = super().should_backup_field_data_for_same_type_update(
            old_field, new_field_attrs
        )
        # Backup the field if the output type changes because
        ai_output_changed = (
            "ai_output_type" in new_field_attrs
            and new_field_attrs["ai_output_type"]
            and new_field_attrs["ai_output_type"] != old_field.ai_output_type
        )
        if backup or ai_output_changed:
            return True

        long_text_type = field_type_registry.get_by_type(LongTextFieldType)
        return (
            old_field.ai_output_type == TextAIFieldOutputType.type
            and long_text_type.should_backup_field_data_for_same_type_update(
                old_field, new_field_attrs
            )
        )
