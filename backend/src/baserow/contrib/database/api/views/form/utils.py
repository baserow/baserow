from typing import Type, Union

from django.contrib.auth.models import AbstractUser, AnonymousUser
from django.core.exceptions import ValidationError

from itsdangerous import SignatureExpired
from rest_framework.fields import empty

from baserow.contrib.database.fields.models import FormViewEditRowField
from baserow.contrib.database.fields.utils.row_edit import verify_and_decode_edit_token
from baserow.contrib.database.rows.exceptions import RowDoesNotExist
from baserow.contrib.database.table.models import GeneratedTableModel
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.models import FormView
from baserow.contrib.database.views.validators import (
    allow_only_specific_select_options_factory,
    no_empty_form_values_when_required_validator,
)

from .exceptions import ExpiredEditRowTokenError, InvalidEditRowTokenError


def get_row_by_edit_token(
    user: Union[AbstractUser, AnonymousUser],
    form: FormView,
    token: str,
    model: Type[GeneratedTableModel],
) -> GeneratedTableModel:
    """
    Validates the edit token against the given form view and returns its row.

    The token payload must contain `view_slug`, `field_id`, and
    `cell_uuid`. Validation checks:

    1. The token signature is valid.
    2. The `view_slug` matches the form view's current slug (rotating the
       slug invalidates all existing tokens).
    3. The `field_id` references a `FormViewEditRowField` linked to this
       form view.
    4. For a token handed to a visitor of a publicly shared view, that view
       still gives access to the row: it's shared at the same address with the
       same password, and it shows the field and the row.

    :param user: The user who uses the token.
    :param form: The form view the token must belong to.
    :param token: The signed edit token string.
    :param model: The model of the form's table.
    :raises ExpiredEditRowTokenError: If the token of a public view ran out, or
        the view no longer gives access to the row.
    :raises InvalidEditRowTokenError: If the token is missing, invalid, or
        does not match the form view.
    :raises RowDoesNotExist: If the row of the token doesn't exist.
    :return: The row to edit.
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
    if not FormViewEditRowField.objects.filter(id=field_id, form_view=form).exists():
        raise InvalidEditRowTokenError()

    cell_uuid = data["cell_uuid"]
    try:
        row = model.objects.get(**{f"field_{field_id}": cell_uuid})
    except (model.DoesNotExist, ValidationError) as exc:
        raise RowDoesNotExist(cell_uuid) from exc

    if data["from_public_view"] and not ViewHandler().is_public_view_row_edit_allowed(
        user,
        data["public_view_slug"],
        data["public_view_password_fingerprint"],
        field_id,
        row.id,
    ):
        raise ExpiredEditRowTokenError()

    return row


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
