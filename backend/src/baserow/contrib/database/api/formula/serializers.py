from typing import Iterable

from rest_framework import serializers

from baserow.contrib.database.fields.dependencies.circular_reference_checker import (
    get_all_field_dependencies_for_fields,
)
from baserow.contrib.database.fields.field_types import FormulaFieldType
from baserow.contrib.database.fields.models import Field, FormulaField
from baserow.contrib.database.fields.registries import field_type_registry


class TypeFormulaRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = FormulaField
        fields = ("formula", "name")


class TypeFormulaResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = FormulaField
        fields = list(
            set(FormulaFieldType.serializer_field_names)
            - {"available_collaborators", "select_options", "number_negative"}
        )


def get_formula_select_options(fields: Iterable[Field]) -> dict[int, list]:
    """
    Returns the select options of the formula fields that can represent them, by
    field id, using one dependency query and one select option query for all fields.
    Select options are needed for view filters in the frontend, but the query is
    potentially slow, so fields that can't represent them are skipped.
    """

    from baserow.contrib.database.fields.models import SelectOption

    fields = [
        field
        for field in fields
        if isinstance(field, FormulaField)
        and field_type_registry.get_by_model(field).can_represent_select_options(field)
    ]
    deps_by_field_id = get_all_field_dependencies_for_fields(fields)
    select_options = SelectOption.objects.filter(
        field_id__in=set().union(*deps_by_field_id.values()),
        field__trashed=False,
    )
    return {
        field_id: [option for option in select_options if option.field_id in deps]
        for field_id, deps in deps_by_field_id.items()
    }


class BaserowFormulaSelectOptionsSerializer(serializers.ListField):
    def to_representation(self, data):
        field = data.instance

        # Views serializing many fields can compute them for all at once, see
        # `get_formula_select_options`.
        select_options_by_field_id = self.context.get("formula_select_options") or {}
        if field.id not in select_options_by_field_id:
            select_options_by_field_id = get_formula_select_options([field])

        return [
            self.child.to_representation(item)
            for item in select_options_by_field_id.get(field.id, [])
        ]
