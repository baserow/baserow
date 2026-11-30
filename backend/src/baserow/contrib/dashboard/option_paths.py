"""Raw dropdown option references, shared by validation, import and extraction."""

from rest_framework import serializers

from baserow.contrib.dashboard.data_providers import (
    dashboard_options_data_provider_registry,
)
from baserow.core.formula import BaserowFormulaObject
from baserow.core.formula.parser.exceptions import BaserowFormulaSyntaxError
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.utils import to_path


def get_raw_options_path(options):
    """Identify provider paths while retaining previously saved literal raw values."""
    options = BaserowFormulaObject.to_formula(options)
    if options.get("mode") == "raw" and options.get("formula", "").startswith(
        "table_context."
    ):
        return to_path(options["formula"])
    return None


class WidgetOptionsSerializerField(FormulaSerializerField):
    """Validate raw provider references in the same scope as option formulas."""

    def to_internal_value(self, data):
        options = super().to_internal_value(data)
        if path := get_raw_options_path(options):
            try:
                provider = dashboard_options_data_provider_registry.get(path[0])
                provider.is_valid(path[1:], self.validation_context)
                if (
                    len(path) != 3
                    or not path[2].startswith("field_")
                    or not path[2][6:].isdigit()
                ):
                    raise BaserowFormulaSyntaxError("Choose a field with options.")
            except BaserowFormulaSyntaxError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        return options
