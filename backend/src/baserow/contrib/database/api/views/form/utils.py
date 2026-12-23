from typing import Tuple

from itsdangerous import SignatureExpired
from rest_framework.fields import empty

from baserow.contrib.database.fields.models import FormViewEditRowField
from baserow.contrib.database.fields.utils.row_edit import verify_and_decode_edit_token
from baserow.contrib.database.views.models import FormView
from baserow.contrib.database.views.validators import (
    allow_only_specific_select_options_factory,
    no_empty_form_values_when_required_validator,
)

from .exceptions import ExpiredEditRowTokenError, InvalidEditRowTokenError


def decode_and_validate_edit_token(form: FormView, token: str) -> Tuple[str, int]:
    """
    Decode the edit token and validate it against the given form view.

    The token payload must contain `view_slug`, `field_id`, and
    `cell_uuid`. Validation checks:

    1. The token signature is valid.
    2. The `view_slug` matches the form view's current slug (rotating the
       slug invalidates all existing tokens).
    3. The `field_id` references a `FormViewEditRowField` linked to this
       form view.
    4. For a token handed to a visitor of a publicly shared view, the field
       still allows editing from public views.

    :param form: The form view the token must belong to.
    :param token: The signed edit token string.
    :raises ExpiredEditRowTokenError: If the token of a public view ran out.
    :raises InvalidEditRowTokenError: If the token is missing, invalid, or
        does not match the form view.
    :return: A (cell_uuid, field_id) tuple extracted from the valid token.
    """

    if not token:
        raise InvalidEditRowTokenError()

    try:
        data = verify_and_decode_edit_token(token)
    except SignatureExpired as exc:
        raise ExpiredEditRowTokenError() from exc
    if data is None or data.get("view_slug") != form.slug:
        raise InvalidEditRowTokenError()

    field_id = data.get("field_id")
    fields = FormViewEditRowField.objects.filter(id=field_id, form_view=form)
    if data["from_public_view"]:
        fields = fields.filter(allow_public_view_edit=True)
    if not fields.exists():
        raise InvalidEditRowTokenError()

    return data["cell_uuid"], field_id


def build_field_kwargs_for_options(
    model, options, enforce_required=False, existing_row=None
):
    """
    Builds `field_kwargs` for the row serializer based on the form view's
    active field options.

    When *enforce_required* is ``True`` (used by the submit endpoint), fields
    marked as required will get ``required=True`` and the "not empty" validator.

    When *existing_row* is provided (used by the edit endpoint), the select
    options the row already holds are accepted next to the ones the form allows,
    so that a row can be saved without changing a value the form wouldn't offer.
    """

    field_kwargs = {}
    for option in options:
        validators = []
        o = {}
        if enforce_required and option.is_required():
            o["required"] = True
            o["default"] = empty
            validators.append(no_empty_form_values_when_required_validator)
        field_object = model._field_objects[option.field_id]
        name = field_object["name"]
        field_type = field_object["type"]
        if not option.include_all_select_options and field_type.can_have_select_options:
            allowed_ids = [
                allowed_select_option.id
                for allowed_select_option in option.allowed_select_options.all()
            ]
            if existing_row is not None:
                existing = field_type.get_internal_value_from_db(existing_row, name)
                if isinstance(existing, list):
                    allowed_ids.extend(existing)
                elif existing is not None:
                    allowed_ids.append(existing)
            validators.append(
                allow_only_specific_select_options_factory(
                    allowed_ids, list(field_object["field"].select_options.all())
                )
            )
        if len(validators) > 0:
            o["validators"] = validators
            field_kwargs[name] = o
    return field_kwargs
