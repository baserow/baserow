from typing import TYPE_CHECKING, Any, Dict, Optional

from django.conf import settings
from django.utils.crypto import salted_hmac

from itsdangerous import (
    BadSignature,
    SignatureExpired,
    URLSafeSerializer,
    URLSafeTimedSerializer,
)

from baserow.core.utils import get_embedded_share_url

if TYPE_CHECKING:
    from baserow.contrib.database.views.models import FormView, View


def _get_row_edit_signer():
    return URLSafeSerializer(settings.SECRET_KEY, salt="form-view-edit-row")


def _get_public_view_row_edit_signer():
    return URLSafeTimedSerializer(
        settings.SECRET_KEY, salt="form-view-edit-row-public-view"
    )


def generate_row_edit_token(view_slug: str, field_id: int, cell_uuid: str) -> str:
    """
    Generate a signed, URL-safe token encoding the view slug, field ID, and
    per-cell UUID.

    :param view_slug: The slug of the form view.
    :param field_id: The primary key of the form_view_edit_row field.
    :param cell_uuid: The unique UUID stored in the row's edit-link cell.
    :return: A URL-safe signed token string.
    """

    return _get_row_edit_signer().dumps(
        {"view_slug": view_slug, "field_id": field_id, "cell_uuid": cell_uuid}
    )


def build_row_edit_url(cell_uuid: str, form_view: "FormView", field_id: int) -> str:
    """
    Build the full public URL that lets a visitor edit a row via a form view.

    :param cell_uuid: The unique UUID stored in the row's edit-link cell.
    :param form_view: The form view instance.
    :param field_id: The primary key of the form_view_edit_row field.
    :return: The absolute edit URL.
    """

    token = generate_row_edit_token(form_view.slug, field_id, cell_uuid)
    return get_embedded_share_url(f"form/{form_view.slug}/?edit_token={token}")


def get_public_view_password_fingerprint(view: "View") -> str:
    """
    Identifies the password of a publicly shared view without exposing it, so that
    a token can tell whether the password was added, changed or removed since.

    :param view: The publicly shared view.
    :return: The fingerprint, which changes together with the password.
    """

    return salted_hmac(
        "form-view-edit-row-public-view-password", view.public_view_password
    ).hexdigest()


def build_public_view_row_edit_url(
    cell_uuid: str, form_view: "FormView", field_id: int, public_view: "View"
) -> str:
    """
    Build the URL that lets a visitor of a publicly shared view edit a row via
    a form view. Unlike the one of `build_row_edit_url`, it stops working after
    `BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_MAX_AGE_SECONDS`, or as soon as that view
    no longer gives access to the row.

    :param cell_uuid: The unique UUID stored in the row's edit-link cell.
    :param form_view: The form view instance.
    :param field_id: The primary key of the form_view_edit_row field.
    :param public_view: The publicly shared view the link is given from.
    :return: The absolute edit URL.
    """

    token = _get_public_view_row_edit_signer().dumps(
        {
            "view_slug": form_view.slug,
            "field_id": field_id,
            "cell_uuid": cell_uuid,
            "public_view_slug": public_view.slug,
            "public_view_password_fingerprint": get_public_view_password_fingerprint(
                public_view
            ),
        }
    )
    return get_embedded_share_url(f"form/{form_view.slug}/?edit_token={token}")


def verify_and_decode_edit_token(token: str) -> Optional[Dict[str, Any]]:
    """
    Decode and verify a row edit token, either a permanent one or a short-lived
    one that was handed to a visitor of a publicly shared view.

    :param token: The signed token string to verify.
    :return: The payload dict containing `view_slug`, `field_id`, `cell_uuid`
        and `from_public_view`, or `None` if the token is invalid. The one of a
        publicly shared view also has its `public_view_slug` and
        `public_view_password_fingerprint`.
    :raises SignatureExpired: If it's a valid short-lived token that ran out.
    """

    try:
        return {**_get_row_edit_signer().loads(token), "from_public_view": False}
    except BadSignature:
        pass

    try:
        data = _get_public_view_row_edit_signer().loads(
            token, max_age=settings.BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_MAX_AGE_SECONDS
        )
    except SignatureExpired:
        raise
    except BadSignature:
        return None
    return {**data, "from_public_view": True}
