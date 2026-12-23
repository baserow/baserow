from django.core.exceptions import ValidationError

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

    # The first option with a name wins, the same as when the value is saved.
    ids_by_name = {option.value: option.id for option in reversed(select_options)}

    def allow_only_specific_select_options(value):
        if not isinstance(value, list):
            value = [value]
        for v in value:
            option_id = ids_by_name.get(v) if isinstance(v, str) else v
            if option_id not in allowed_select_option_ids:
                raise ValidationError(
                    f"The provided select option {v} is not allowed.", code="invalid"
                )

    return allow_only_specific_select_options


def value_is_empty_for_required_form_field(value):
    return value in EMPTY_VALUES or value is False
