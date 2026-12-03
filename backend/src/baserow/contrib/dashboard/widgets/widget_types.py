import re
from copy import deepcopy
from datetime import date
from typing import Any

from rest_framework import serializers

from baserow.contrib.dashboard.data_providers import (
    dashboard_options_data_provider_registry,
)
from baserow.contrib.dashboard.data_sources.handler import DashboardDataSourceHandler
from baserow.contrib.dashboard.data_sources.models import DashboardDataSource
from baserow.contrib.dashboard.option_paths import (
    WidgetOptionsSerializerField,
    get_raw_options_path,
    import_widget_options,
)
from baserow.contrib.dashboard.types import WidgetDict
from baserow.contrib.dashboard.widgets.models import Widget
from baserow.contrib.database.views.constants import SINGLE_DATE_FILTER_TYPES
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowAggregateRowsUserServiceType,
)
from baserow.core.formula import (
    BaserowFormulaException,
    BaserowFormulaObject,
    resolve_formula,
)
from baserow.core.formula.literals import get_direct_reference_path
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW
from baserow.core.services.registries import service_type_registry

from .exceptions import InvalidDashboardFilterValue
from .mixins import DisplayWidgetTypeMixin, FilterWidgetTypeMixin
from .models import DateFilterWidget, SummaryWidget, TextFilterWidget
from .registries import WidgetType
from .types import WidgetGridLayout

# Bound what anonymous visitors of a public dashboard can make a dispatch filter
# on: every selected value becomes a separate condition in the query.
TEXT_FILTER_MAX_SELECTED_VALUES = 100
TEXT_FILTER_MAX_VALUE_LENGTH = 1000
TEXT_FILTER_NUMBER_PATTERN = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)")


def normalize_text_filter_number(value: str) -> str | None:
    """Normalize a decimal separator while keeping the full precision as text."""
    if value == "":
        return ""
    value = value.strip()
    if TEXT_FILTER_NUMBER_PATTERN.fullmatch(value) is None:
        return None
    return value.replace(",", ".")


class SummaryWidgetType(DisplayWidgetTypeMixin, WidgetType):
    type = "summary"
    model_class = SummaryWidget
    grid_layout = WidgetGridLayout(
        default_width=2,
        default_height=4,
        min_width=1,
        min_height=4,
        max_width=6,
        max_height=6,
    )
    serializer_field_names = ["data_source_id"]
    serializer_field_overrides = {
        "data_source_id": serializers.PrimaryKeyRelatedField(
            queryset=DashboardDataSource.objects.all(),
            required=False,
            default=None,
            help_text="References a data source field for the widget.",
        ),
    }
    request_serializer_field_names = []
    request_serializer_field_overrides = {}

    class SerializedDict(WidgetDict):
        data_source_id: int

    def prepare_value_for_db(self, values: dict, instance: Widget | None = None):
        if instance is None:
            # When the widget is being created we want to automatically
            # create a data source for it
            available_name = DashboardDataSourceHandler().find_unused_data_source_name(
                values["dashboard"], "WidgetDataSource"
            )
            data_source = DashboardDataSourceHandler().create_data_source(
                dashboard=values["dashboard"],
                name=available_name,
                service_type=service_type_registry.get(
                    LocalBaserowAggregateRowsUserServiceType.type
                ),
            )
            values["data_source"] = data_source
        return values

    def after_delete(self, instance: Widget):
        DashboardDataSourceHandler().delete_data_source(instance.data_source)

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: dict[str, Any],
        **kwargs,
    ) -> Any:
        if prop_name == "data_source_id" and value:
            return id_mapping["dashboard_data_sources"][value]

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            **kwargs,
        )

    def serialize_property(
        self,
        instance: Widget,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        if prop_name == "data_source_id":
            return instance.data_source_id

        return super().serialize_property(
            instance,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )


class FilterWidgetType(FilterWidgetTypeMixin, WidgetType):
    allowed_fields = [
        *WidgetType.allowed_fields,
        "target_filters",
        "apply_to_new_widgets",
    ]
    serializer_field_names = ["target_filters", "apply_to_new_widgets"]
    public_serializer_field_overrides: dict[str, Any] = {}
    serializer_field_overrides = {
        "target_filters": serializers.JSONField(required=False),
        "apply_to_new_widgets": serializers.BooleanField(
            required=False,
            help_text=(
                "Also filter widgets that start showing a table this filter already "
                "applies to, using the first widget's conditions on that table."
            ),
        ),
    }
    grid_layout = WidgetGridLayout(
        default_width=2,
        default_height=2,
        min_width=1,
        min_height=2,
        max_width=6,
        max_height=3,
    )

    class SerializedDict(WidgetDict):
        target_filters: list
        apply_to_new_widgets: bool

    def prepare_edited_values(self, values, instance):
        """
        Widgets the editor links without conditions get the conditions of the
        first widget of their table. Undo and redo restore links as they were,
        including links deliberately left without conditions.
        """

        if "target_filters" in values:
            from .filter_setup import copy_new_target_conditions

            links = copy_new_target_conditions(instance, values["target_filters"])
            if links != values["target_filters"]:
                self.validate_target_filters(links, instance.dashboard_id)
                values["target_filters"] = links
        return super().prepare_edited_values(values, instance)


class DashboardDateField(serializers.DateField):
    """Accept the calendar date format shared by widget settings and viewer input."""

    def to_internal_value(self, value: date | str) -> date:
        parsed_date = super().to_internal_value(value)
        if isinstance(value, str) and value != parsed_date.isoformat():
            self.fail("invalid", format="YYYY-MM-DD")
        return parsed_date


def validate_date_range(start: date | str, end: date | str) -> dict[str, str]:
    """The public filter value is a pair of ordered ISO calendar dates."""
    field = DashboardDateField()
    start = field.run_validation(start)
    end = field.run_validation(end)
    if start > end:
        raise serializers.ValidationError(
            "The end date must be on or after the start date."
        )
    return {"start": start.isoformat(), "end": end.isoformat()}


def clear_other_mode_references(links, widget_id, mode):
    """
    Blank the conditions that read the date filter's value in the shape of the
    other mode: the whole value in range mode, or a range end in date mode. These
    are the formulas the condition editor's picker writes. Formulas written by
    hand are kept as they are. Returns a copy, so undo still has the originals.
    """

    path = ["widget_data", str(widget_id)]
    stale = (
        [path + ["start"], path + ["end"]]
        if mode == DateFilterWidget.Mode.DATE
        else [path]
    )
    links = deepcopy(links)
    for link in links:
        for key in ("group", "alternative_group"):
            for condition in (link.get(key) or {}).get("filters", []):
                value = BaserowFormulaObject.to_formula(condition.get("value", ""))
                if (
                    value["mode"] != BASEROW_FORMULA_MODE_RAW
                    and get_direct_reference_path(value["formula"]) in stale
                ):
                    condition["value"] = {**value, "formula": ""}
    return links


class DateFilterWidgetType(FilterWidgetType):
    type = "date_filter"
    model_class = DateFilterWidget
    value_condition_types = SINGLE_DATE_FILTER_TYPES
    date_fields = ["mode", "default_value", "default_end_date", "date_format"]
    allowed_fields = [*FilterWidgetType.allowed_fields, *date_fields]
    serializer_field_names = [*FilterWidgetType.serializer_field_names, *date_fields]
    public_serializer_field_names = [
        *FilterWidgetType.public_serializer_field_names,
        *date_fields,
    ]

    serializer_field_overrides = {
        **FilterWidgetType.serializer_field_overrides,
        "default_value": DashboardDateField(allow_null=True, required=False),
        "default_end_date": DashboardDateField(allow_null=True, required=False),
    }

    class SerializedDict(FilterWidgetType.SerializedDict):
        mode: str
        default_value: str | None
        default_end_date: str | None
        date_format: str

    def prepare_value_for_db(self, values, instance=None):
        self._prepare_defaults(values, instance)
        return super().prepare_value_for_db(values, instance)

    def prepare_edited_values(self, values, instance):
        values = super().prepare_edited_values(values, instance)
        mode = values.get("mode", instance.mode)
        if mode != instance.mode:
            links = values.get("target_filters", instance.target_filters)
            updated = clear_other_mode_references(links, instance.id, mode)
            if updated != links:
                values["target_filters"] = updated
        return values

    def create_instance_from_serialized(self, serialized_values, **kwargs):
        self._prepare_defaults(serialized_values)
        return super().create_instance_from_serialized(serialized_values, **kwargs)

    @staticmethod
    def _prepare_defaults(values, instance=None):
        """Keep saved defaults complete when changing mode, restoring or importing."""
        if not {"mode", "default_value", "default_end_date"}.intersection(values):
            return

        mode = values.get(
            "mode", instance.mode if instance else DateFilterWidget.Mode.DATE
        )
        start = values.get("default_value", getattr(instance, "default_value", None))
        end = values.get(
            "default_end_date", getattr(instance, "default_end_date", None)
        )
        switching_mode = instance is not None and mode != instance.mode
        if mode == DateFilterWidget.Mode.DATE:
            end = values.get("default_end_date")
            if end is not None:
                raise serializers.ValidationError(
                    {"default_end_date": "An end date is only available in range mode."}
                )
            if switching_mode and "default_value" not in values:
                start = (
                    instance.default_value
                    if instance.default_value == instance.default_end_date
                    else None
                )
        elif mode == DateFilterWidget.Mode.RANGE:
            if switching_mode and not {
                "default_value",
                "default_end_date",
            }.intersection(values):
                end = start
            if (start is None) != (end is None):
                missing = "default_value" if start is None else "default_end_date"
                raise serializers.ValidationError(
                    {missing: "Set both dates for a default range."}
                )
            if start is not None:
                try:
                    validate_date_range(start, end)
                except serializers.ValidationError as exc:
                    raise serializers.ValidationError(
                        {"default_end_date": exc.detail}
                    ) from exc
        else:
            raise serializers.ValidationError({"mode": "Unknown date filter mode."})
        values.update(default_value=start, default_end_date=end)

    def get_runtime_filter(self, widget, target, dispatch_context):
        """
        Leave out the date conditions without a date to compare to, like a cleared
        condition or a formula that doesn't fit the current mode: it gives nothing
        in date mode and the whole range in range mode. A date filter without a
        date would otherwise match no rows.
        """

        group = super().get_runtime_filter(widget, target, dispatch_context)
        if group is None:
            return None

        # The alternative group can also contain operators that need no value.
        filters = [
            condition
            for condition in group.get("filters", [])
            if condition["type"] not in self.value_condition_types
            or self._has_value(condition, dispatch_context)
        ]
        return {**group, "filters": filters} if filters else None

    @staticmethod
    def _has_value(condition, dispatch_context) -> bool:
        try:
            value = resolve_formula(
                BaserowFormulaObject.to_formula(condition.get("value", "")),
                formula_runtime_function_registry,
                dispatch_context,
            )
        except Exception:
            # Kept, so that applying the filter reports why it can't be resolved.
            return True
        # A whole range isn't a date to compare to either. A list of dates is, as
        # each of them is applied.
        return value not in (None, "", []) and not isinstance(value, dict)

    def get_dispatch_data(self, widget: DateFilterWidget, values: dict[str, Any]):
        if str(widget.id) in values:
            return values[str(widget.id)]
        if widget.mode == DateFilterWidget.Mode.RANGE and widget.default_value:
            return {"start": widget.default_value, "end": widget.default_end_date}
        return widget.default_value or ""

    def validate_dispatch_data(
        self, widget: DateFilterWidget, value: Any
    ) -> str | dict[str, str]:
        if value == "":
            return ""
        if widget.mode == DateFilterWidget.Mode.RANGE:
            if not isinstance(value, dict) or value.keys() != {"start", "end"}:
                raise InvalidDashboardFilterValue(
                    "Expected a date range with a start and an end."
                )
            return validate_date_range(value["start"], value["end"])
        if isinstance(value, dict):
            raise InvalidDashboardFilterValue("Expected a single date.")
        return DashboardDateField().run_validation(value).isoformat()

    def serialize_property(
        self, instance: Widget, prop_name: str, *args: Any, **kwargs: Any
    ) -> Any:
        value = super().serialize_property(instance, prop_name, *args, **kwargs)
        return value.isoformat() if isinstance(value, date) else value


class TextFilterWidgetType(FilterWidgetType):
    type = "text_filter"
    model_class = TextFilterWidget
    allowed_fields = [
        *FilterWidgetType.allowed_fields,
        "mode",
        "input_format",
        "multiple",
        "options",
        "placeholder",
        "default_value",
    ]
    serializer_field_names = [
        *FilterWidgetType.serializer_field_names,
        "mode",
        "input_format",
        "multiple",
        "options",
        "placeholder",
        "default_value",
    ]
    public_serializer_field_names = [
        "options",
        "mode",
        "input_format",
        "multiple",
        "placeholder",
        "default_value",
        *FilterWidgetType.public_serializer_field_names,
    ]
    serializer_field_overrides = {
        **FilterWidgetType.serializer_field_overrides,
        "options": WidgetOptionsSerializerField(
            data_provider_type_registry=dashboard_options_data_provider_registry,
        ),
    }
    public_serializer_field_overrides = {
        "options": serializer_field_overrides["options"]
    }

    class SerializedDict(FilterWidgetType.SerializedDict):
        mode: str
        input_format: str
        multiple: bool
        options: dict
        placeholder: str
        default_value: str | list[str]

    def prepare_value_for_db(self, values, instance=None):
        """Validate option paths in their dashboard and normalize saved defaults."""
        if "options" in values:
            dashboard_id = instance.dashboard_id if instance else values["dashboard"].id
            field = WidgetOptionsSerializerField(
                data_provider_type_registry=dashboard_options_data_provider_registry,
                validation_context={"dashboard_id": dashboard_id},
            )
            try:
                values["options"] = field.run_validation(values["options"])
            except serializers.ValidationError as exc:
                raise serializers.ValidationError({"options": exc.detail}) from exc
        if instance is None or {
            "default_value",
            "mode",
            "multiple",
            "input_format",
        }.intersection(values):
            values["default_value"] = self.normalize_default_value(
                values.get("default_value", getattr(instance, "default_value", "")),
                values.get(
                    "mode", getattr(instance, "mode", TextFilterWidget.Mode.INPUT)
                ),
                values.get("multiple", getattr(instance, "multiple", False)),
                values.get(
                    "input_format",
                    getattr(
                        instance, "input_format", TextFilterWidget.InputFormat.TEXT
                    ),
                ),
                clear_invalid_number="default_value" not in values,
            )
        return super().prepare_value_for_db(values, instance)

    def normalize_default_value(
        self, value, mode, multiple, input_format, *, clear_invalid_number=False
    ):
        """Store a list for multiple dropdowns and one string for other modes."""
        if not isinstance(value, str) and not (
            isinstance(value, list) and all(isinstance(item, str) for item in value)
        ):
            raise serializers.ValidationError(
                {"default_value": "Expected text or a list of text values."}
            )
        defaults = value if isinstance(value, list) else [value] if value else []
        if len(defaults) > TEXT_FILTER_MAX_SELECTED_VALUES or any(
            len(item) > TEXT_FILTER_MAX_VALUE_LENGTH for item in defaults
        ):
            # Defaults are dispatched like visitor values, so they share the limits.
            raise serializers.ValidationError(
                {
                    "default_value": (
                        f"Expected at most {TEXT_FILTER_MAX_SELECTED_VALUES} values "
                        f"of up to {TEXT_FILTER_MAX_VALUE_LENGTH} characters."
                    )
                }
            )
        if mode == TextFilterWidget.Mode.DROPDOWN and multiple:
            return defaults
        value = defaults[0] if defaults else ""
        if (
            mode == TextFilterWidget.Mode.INPUT
            and input_format == TextFilterWidget.InputFormat.NUMBER
        ):
            normalized = normalize_text_filter_number(value)
            if normalized is not None:
                return normalized
            if clear_invalid_number:
                return ""
            raise serializers.ValidationError(
                {"default_value": "Enter a valid number."}
            )
        return value

    def get_dispatch_data(self, widget, values):
        key = str(widget.id)
        if key in values:
            return values[key]
        return self.normalize_default_value(
            widget.default_value, widget.mode, widget.multiple, widget.input_format
        )

    def after_import(self, widget, id_mapping, **kwargs):
        updated_models = super().after_import(widget, id_mapping, **kwargs)
        widget.default_value = self.normalize_default_value(
            widget.default_value, widget.mode, widget.multiple, widget.input_format
        )
        widget.options = import_widget_options(widget.options, id_mapping)
        updated_models.add(widget)
        return updated_models

    def extract_properties(self, instance, **kwargs):
        """Include raw provider references when publishing table option metadata."""
        from baserow.core.utils import merge_dicts_no_duplicates

        properties = super().extract_properties(instance, **kwargs)
        if instance.mode == TextFilterWidget.Mode.DROPDOWN:
            if path := get_raw_options_path(instance.options):
                provider = dashboard_options_data_provider_registry.get(path[0])
                try:
                    properties = merge_dicts_no_duplicates(
                        properties, provider.extract_properties(path[1:], **kwargs)
                    )
                except (BaserowFormulaException, ValueError):
                    # Invalid saved references must not prevent public rendering.
                    pass
        return properties

    def formula_generator(self, instance):
        """Include option formulas only while the widget uses dropdown choices."""
        yield from super().formula_generator(instance)
        if instance.mode == TextFilterWidget.Mode.DROPDOWN:
            new_formula = yield instance.options
            if new_formula is not None:
                instance.options = new_formula
                yield instance

    def validate_dispatch_data(self, widget, value):
        """
        Accept one text value, or a bounded list of them for multiple dropdowns.
        """

        multiple = widget.mode == TextFilterWidget.Mode.DROPDOWN and widget.multiple
        # A visitor whose page predates a switch between single and multiple
        # selection still sends the previous shape: keep their selection, or its
        # first value when only one can be selected now.
        if multiple and isinstance(value, str):
            value = [value] if value else []
        elif not multiple and isinstance(value, list):
            value = value[0] if value else ""
        if multiple:
            if not isinstance(value, list) or any(
                not isinstance(item, str) for item in value
            ):
                raise serializers.ValidationError(
                    "Expected a list of string filter values."
                )
            if len(value) > TEXT_FILTER_MAX_SELECTED_VALUES:
                raise serializers.ValidationError(
                    f"Select at most {TEXT_FILTER_MAX_SELECTED_VALUES} filter values."
                )
            values = value
        elif not isinstance(value, str):
            raise serializers.ValidationError("Expected a string filter value.")
        else:
            values = [value]
        if any(len(item) > TEXT_FILTER_MAX_VALUE_LENGTH for item in values):
            raise serializers.ValidationError(
                f"Filter values are limited to {TEXT_FILTER_MAX_VALUE_LENGTH} "
                "characters."
            )
        if (
            widget.mode == TextFilterWidget.Mode.INPUT
            and widget.input_format == TextFilterWidget.InputFormat.NUMBER
        ):
            normalized = normalize_text_filter_number(value)
            if normalized is None:
                raise InvalidDashboardFilterValue("Enter a valid number.")
            return normalized
        return value
