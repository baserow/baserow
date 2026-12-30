"""Finds every secret stored in an encrypted column, and converts them in place."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import partial
from itertools import batched
from typing import Any

from django.apps import apps
from django.db import DEFAULT_DB_ALIAS, transaction
from django.db.models import F, Manager, Model, Q, QuerySet
from django.db.models.functions import Cast

from baserow.core.encryption import (
    DecryptionError,
    decrypt,
    encrypt,
    get_key_id,
    get_key_ring,
    is_encrypted,
)
from baserow.core.fields import EncryptedFieldMixin

BATCH_SIZE = 500

Failure = tuple[Any, str]
"""The primary key of a row, and why one of its secrets can't be converted."""


@dataclass(frozen=True)
class Conversion:
    """What to do with each secret of a column, given as it's stored."""

    applies: Callable[[str], bool]
    convert: Callable[[str], str]
    candidates: Q = dataclass_field(default_factory=Q)
    """Narrows in SQL the rows to read, so a run with nothing to do reads none."""


def encrypted_columns() -> Iterator[tuple[type[Model], EncryptedFieldMixin]]:
    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if isinstance(field, EncryptedFieldMixin) and field.model is model:
                yield model, field


def reencryption(field: EncryptedFieldMixin) -> Conversion:
    """
    :param field: The encrypted field of the column.
    :return: Encrypts with the current key what another key encrypted, and plain text
        unless the column still stores it that way.
    """

    primary_id = get_key_ring().primary_id

    def applies(stored: str) -> bool:
        key_id = get_key_id(stored)
        if key_id is None:
            return not field.writes_plain_text
        return key_id != primary_id

    def convert(stored: str) -> str:
        secret = decrypt(stored, field.context) if is_encrypted(stored) else stored
        return _encrypt_and_verify(field, secret)

    return Conversion(applies, convert)


def plain_text_encryption(field: EncryptedFieldMixin) -> Conversion:
    """
    :param field: The encrypted field of the column.
    :return: Only encrypts plain text, unless the column still stores it that way.
    """

    return Conversion(
        applies=lambda stored: not (field.writes_plain_text or is_encrypted(stored)),
        convert=partial(_encrypt_and_verify, field),
        candidates=field.may_hold_plain_text("stored"),
    )


def decryption(field: EncryptedFieldMixin) -> Conversion:
    """
    :param field: The encrypted field of the column.
    :return: Turns every secret back into plain text, except one that would be read as
        encrypted afterwards.
    """

    def convert(stored: str) -> str:
        secret = decrypt(stored, field.context)
        if is_encrypted(secret):
            raise DecryptionError(
                f"A secret in {field.context} looks encrypted itself, so it can't be "
                "stored as plain text."
            )
        return secret

    return Conversion(is_encrypted, convert)


def stored_rows(model: type[Model], field: EncryptedFieldMixin) -> QuerySet:
    """
    :param model: The model that has the column.
    :param field: The encrypted field of the column.
    :return: The rows with something stored in the column, trashed ones included, with
        the stored value as `stored`.
    """

    return (
        _manager(model)
        .annotate(stored=Cast(F(field.attname), field.raw_field()))
        .exclude(stored=field.empty_value)
        .exclude(stored__isnull=True)
    )


def secrets_in(field: EncryptedFieldMixin, stored: Any) -> list[str]:
    """
    :param field: The encrypted field of the column.
    :param stored: What a row stores in it.
    :return: Every secret in it that isn't empty, as it's stored.
    """

    secrets = []

    def collect(secret: str) -> str:
        secrets.append(secret)
        return secret

    field.map_secrets(stored, collect)
    return secrets


def convert_column(
    model: type[Model],
    field: EncryptedFieldMixin,
    conversion: Conversion,
    batch_size: int = BATCH_SIZE,
) -> tuple[int, list[Failure]]:
    """
    Converts the secrets of a column. Only the rows to change are locked, one batch at
    a time, and a secret that fails is left as it is.

    :param model: The model that has the column.
    :param field: The encrypted field of the column.
    :param conversion: What to do with each secret.
    :param batch_size: How many rows are locked together.
    :return: How many secrets were converted, and those that couldn't be.
    """

    pks = (
        pk
        for pk, stored in stored_rows(model, field)
        .filter(conversion.candidates)
        .order_by("pk")
        .values_list("pk", "stored")
        .iterator()
        if any(conversion.applies(secret) for secret in secrets_in(field, stored))
    )
    converted, failures = 0, []
    for batch in batched(pks, batch_size):
        batch_converted, batch_failures = _convert_rows(model, field, conversion, batch)
        converted += batch_converted
        failures.extend(batch_failures)
    return converted, failures


def _encrypt_and_verify(field: EncryptedFieldMixin, secret: str) -> str:
    encrypted = encrypt(secret, field.context)
    if decrypt(encrypted, field.context) != secret:
        raise DecryptionError(f"A value in {field.context} doesn't survive encryption.")
    return encrypted


def _manager(model: type[Model]) -> Manager:
    # Always the primary: a read replica may lag behind what was written.
    return model._base_manager.db_manager(DEFAULT_DB_ALIAS)


def _convert_rows(
    model: type[Model],
    field: EncryptedFieldMixin,
    conversion: Conversion,
    pks: tuple[Any, ...],
) -> tuple[int, list[Failure]]:
    converted, failures = 0, []

    def convert(pk: Any, secret: str) -> str:
        nonlocal converted
        if not conversion.applies(secret):
            return secret
        try:
            result = conversion.convert(secret)
        except DecryptionError as exc:
            failures.append((pk, str(exc)))
            return secret
        converted += 1
        return result

    with transaction.atomic(using=DEFAULT_DB_ALIAS):
        rows = (
            stored_rows(model, field)
            .filter(pk__in=pks)
            .order_by("pk")
            .select_for_update(of=("self",), no_key=True)
            .values_list("pk", "stored")
        )
        updates = []
        for pk, stored in rows:
            value = field.map_secrets(stored, partial(convert, pk))
            if value != stored:
                values = {field.attname: field.stored_value(value)}
                updates.append(model(pk=pk, **values))
        _manager(model).bulk_update(updates, [field.attname])
    return converted, failures
