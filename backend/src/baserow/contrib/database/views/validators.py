from django.core.exceptions import ValidationError

from baserow.contrib.database.fields.utils.select_options import (
    map_select_options_by_name,
)

EMPTY_VALUES = (None, "", b"", [], (), {})


def no_empty_form_values_when_required_validator(value):
    if value_is_empty_for_required_form_field(value):
        raise ValidationError("This field is required.", code="required")


def allow_only_specific_select_options_factory(
    allowed_select_option_ids, select_options
):
    """
    :param allowed_select_option_ids: The ids of the options that are accepted.
    :param select_options: All the options of the field, in their order. Used to
        find the option of a value that is given by name.
    """

    options_by_name = map_select_options_by_name(select_options)

    def allow_only_specific_select_options(value):
        if not isinstance(value, list):
            value = [value]
        for v in value:
            option_id = v
            if isinstance(v, str):
                option = options_by_name.get(v)
                option_id = option.id if option is not None else None
            if option_id not in allowed_select_option_ids:
                raise ValidationError(
                    f"The provided select option {v} is not allowed.", code="invalid"
                )

    return allow_only_specific_select_options


def value_is_empty_for_required_form_field(value):
    return value in EMPTY_VALUES or value is False
