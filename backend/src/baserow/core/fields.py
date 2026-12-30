import decimal
import math
from collections.abc import Callable, Iterable
from functools import cached_property, lru_cache
from typing import Any

from django import forms
from django.conf import settings
from django.core import checks, exceptions, validators
from django.db import models
from django.db.models.fields.related_descriptors import ReverseOneToOneDescriptor
from django.db.transaction import atomic
from django.utils.translation import gettext_lazy as _

from loguru import logger


class SyncedDateTimeField(models.DateTimeField):
    def __init__(self, sync_with=None, sync_with_add=None, *args, **kwargs):
        self.sync_with = sync_with
        self.sync_with_add = sync_with_add
        if sync_with or sync_with_add:
            kwargs["editable"] = False
            kwargs["blank"] = True
        super().__init__(*args, **kwargs)

    def pre_save(self, model_instance, add):
        if add and self.sync_with_add:
            value = getattr(model_instance, self.sync_with_add)
            setattr(model_instance, self.attname, value)
            return value
        elif self.sync_with:
            value = getattr(model_instance, self.sync_with)
            setattr(model_instance, self.attname, value)
            return value
        else:
            return super().pre_save(model_instance, add)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.sync_with or self.sync_with_add:
            kwargs.pop("editable", None)
            kwargs.pop("blank", None)
        return name, path, args, kwargs


class AutoTrueBooleanField(models.BooleanField):
    """
    A `BooleanField` which automatically sets itself to `True` before a save takes
    place. Used by `ROW_NEEDS_BACKGROUND_UPDATE_COLUMN_NAME` to mark a row as
    needing a background update after it's been created or updated.
    """

    def pre_save(self, model_instance, add):
        setattr(model_instance, self.attname, True)
        return super().pre_save(model_instance, add)


class AutoSingleRelatedObjectDescriptor(ReverseOneToOneDescriptor):
    """
    The descriptor that handles the object creation for an AutoOneToOneField.

    This class is inspired by:
    https://github.com/skorokithakis/django-annoying/blob/master/annoying/fields.py
    """

    def __get__(self, instance, instance_type=None):
        model = getattr(self.related, "related_model", self.related.model)

        try:
            return super(AutoSingleRelatedObjectDescriptor, self).__get__(
                instance, instance_type
            )
        except model.DoesNotExist:
            with atomic():
                # Using get_or_create instead() of save() or create() as it better
                # handles race conditions
                obj, _ = model.objects.get_or_create(
                    **{self.related.field.name: instance}
                )

                # Update Django's cache, otherwise first 2 calls to obj.relobj
                # will return 2 different in-memory objects
                self.related.set_cached_value(instance, obj)
                self.related.field.set_cached_value(obj, instance)
                return obj


class AutoOneToOneField(models.OneToOneField):
    """
    OneToOneField creates related object on first call if it doesn't exist yet.
    Use it instead of original OneToOne field.

    example:

        class MyProfile(models.Model):
            user = AutoOneToOneField(User, primary_key=True)
            home_page = models.URLField(max_length=255, blank=True)
            icq = models.IntegerField(max_length=255, null=True)
    """

    def contribute_to_related_class(self, cls, related):
        setattr(
            cls, related.get_accessor_name(), AutoSingleRelatedObjectDescriptor(related)
        )


class LenientDecimalField(models.Field):
    """
    Copy of Django 4.1.X DecimalField that allows NaN values

    This is needed for instance in the formula language that uses NaN
    to store invalid number results for formulas like 1/field('a')
    where field('a') can be zero.
    """

    empty_strings_allowed = False
    default_error_messages = {
        "invalid": _("“%(value)s” value must be a decimal number."),
    }
    description = _("Decimal number")

    def __init__(
        self,
        verbose_name=None,
        name=None,
        max_digits=None,
        decimal_places=None,
        **kwargs,
    ):
        self.max_digits, self.decimal_places = max_digits, decimal_places
        super().__init__(verbose_name, name, **kwargs)

    def check(self, **kwargs):
        errors = super().check(**kwargs)

        digits_errors = [
            *self._check_decimal_places(),
            *self._check_max_digits(),
        ]
        if not digits_errors:
            errors.extend(self._check_decimal_places_and_max_digits(**kwargs))
        else:
            errors.extend(digits_errors)
        return errors

    def _check_decimal_places(self):
        try:
            decimal_places = int(self.decimal_places)
            if decimal_places < 0:
                raise ValueError()
        except TypeError:
            return [
                checks.Error(
                    "DecimalFields must define a 'decimal_places' attribute.",
                    obj=self,
                    id="fields.E130",
                )
            ]
        except ValueError:
            return [
                checks.Error(
                    "'decimal_places' must be a non-negative integer.",
                    obj=self,
                    id="fields.E131",
                )
            ]
        else:
            return []

    def _check_max_digits(self):
        try:
            max_digits = int(self.max_digits)
            if max_digits <= 0:
                raise ValueError()
        except TypeError:
            return [
                checks.Error(
                    "DecimalFields must define a 'max_digits' attribute.",
                    obj=self,
                    id="fields.E132",
                )
            ]
        except ValueError:
            return [
                checks.Error(
                    "'max_digits' must be a positive integer.",
                    obj=self,
                    id="fields.E133",
                )
            ]
        else:
            return []

    def _check_decimal_places_and_max_digits(self, **kwargs):
        if int(self.decimal_places) > int(self.max_digits):
            return [
                checks.Error(
                    "'max_digits' must be greater or equal to 'decimal_places'.",
                    obj=self,
                    id="fields.E134",
                )
            ]
        return []

    @cached_property
    def validators(self):
        return super().validators + [
            validators.DecimalValidator(self.max_digits, self.decimal_places)
        ]

    @cached_property
    def context(self):
        return decimal.Context(prec=self.max_digits)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.max_digits is not None:
            kwargs["max_digits"] = self.max_digits
        if self.decimal_places is not None:
            kwargs["decimal_places"] = self.decimal_places
        return name, path, args, kwargs

    def get_internal_type(self):
        return "DecimalField"

    def to_python(self, value):
        if value is None:
            return value
        if isinstance(value, float):
            if math.isnan(value):
                raise exceptions.ValidationError(
                    self.error_messages["invalid"],
                    code="invalid",
                    params={"value": value},
                )
            return self.context.create_decimal_from_float(value)
        try:
            return decimal.Decimal(value)
        except (decimal.InvalidOperation, TypeError, ValueError):
            raise exceptions.ValidationError(
                self.error_messages["invalid"],
                code="invalid",
                params={"value": value},
            )

    def get_db_prep_save(self, value, connection):
        return connection.ops.adapt_decimalfield_value(
            self.to_python(value), self.max_digits, self.decimal_places
        )

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return self.to_python(value)

    def formfield(self, **kwargs):
        return super().formfield(
            **{
                "max_digits": self.max_digits,
                "decimal_places": self.decimal_places,
                "form_class": forms.DecimalField,
                **kwargs,
            }
        )


def default_boolean_list(num_flags):
    """Returns a default list of False values"""

    return [False] * num_flags


class MultipleFlagField(models.CharField):
    """Stores a list of booleans as a binary string"""

    def __init__(self, num_flags=8, default=None, *args, **kwargs):
        self.num_flags = num_flags
        kwargs.setdefault("max_length", num_flags)  # Ensures max length is set

        # Handle list-based default values properly
        if default is None:
            default = default_boolean_list(num_flags)
        if isinstance(default, list):
            if len(default) != num_flags:
                raise ValueError(f"Default list must have exactly {num_flags} elements")
            # Convert list to string representation
            kwargs["default"] = "".join("1" if flag else "0" for flag in default)
        elif isinstance(default, str):
            if len(default) != num_flags or not set(default).issubset({"0", "1"}):
                raise ValueError(
                    f"Default string must be exactly {num_flags} characters of "
                    "'0' or '1'"
                )
            kwargs["default"] = default
        else:
            raise ValueError(
                "Default must be a list of booleans, a binary string, or None"
            )

        super().__init__(*args, **kwargs)

    def from_db_value(self, value, expression, connection):
        """
        Converts the stored binary string into a list of booleans when retrieving
        from the database
        """

        if value is None:
            return default_boolean_list(self.num_flags)
        return [char == "1" for char in value]

    def to_python(self, value):
        """Ensures the value is always returned as a list of booleans"""

        if isinstance(value, list):
            return value
        return [char == "1" for char in value]

    def get_prep_value(self, value):
        """Converts the list of booleans into a binary string for database storage"""

        if isinstance(value, str):
            # If Django passes the default value as a string, assume it's already in
            # correct format
            if len(value) != self.num_flags or not set(value).issubset({"0", "1"}):
                raise ValueError(
                    f"Stored string must have exactly {self.num_flags} characters of "
                    "'0' or '1'"
                )
            return value
        elif isinstance(value, list):
            if len(value) != self.num_flags:
                raise ValueError(f"List must have exactly {self.num_flags} elements")
            return "".join("1" if flag else "0" for flag in value)
        else:
            raise ValueError(
                "Value must be a list of booleans or a valid binary string"
            )

    def deconstruct(self):
        """Ensures Django migrations correctly store and restore num_flags"""

        name, path, args, kwargs = super().deconstruct()
        kwargs["num_flags"] = self.num_flags  # Add num_flags explicitly
        return name, path, args, kwargs


class UndecryptableSecret(str):
    """
    Stands in for a stored secret that no configured key can decrypt. It's
    stored, so it's truthy: checks that ask whether a secret is set, e.g.
    before its request target changes or to clear it, still see it. Its text is
    empty and must never be sent: callers check `is_unreadable_secret` before
    using it. Saving the row unchanged keeps the stored value for when the key
    is back.
    """

    def __new__(cls, stored: str):
        secret = super().__new__(cls, "")
        secret.stored = stored
        return secret

    def __bool__(self):
        return True


def is_unreadable_secret(value) -> bool:
    """
    :return: Whether the value is a stored secret that can't be decrypted with
        the configured keys, so it can't be used until the key is back or the
        secret is entered again.
    """

    return isinstance(value, UndecryptableSecret)


# Cached, so loading the same rows again doesn't fill the logs.
@lru_cache(maxsize=1024)
def _warn_about_unreadable_secret(reason: str) -> None:
    logger.warning("{} It can't be used until the key is configured.", reason)


class EncryptedFieldMixin:
    """
    Encrypts the secrets of a column at rest, for secrets Baserow sends to other
    services, never for values it looks up: each write uses a fresh nonce, so
    equal values are stored differently. Empty values stay empty, and plain text
    written before the field was encrypted is still read as is.

    Values are decrypted when read from the database and by `to_python`, which
    Django calls to load serialized dumps. Whatever is assigned and saved is
    encrypted as given, so a stored ciphertext written back is never decrypted
    for whoever wrote it. `full_clean()` validates without decrypting. Only trusted
    input may go through `to_python`, i.e. fixtures and dumps, never values a user
    sends.
    """

    allowed_lookups: tuple[str, ...] = ("isnull",)
    """
    Comparing ciphertexts never matches, so any other lookup fails loudly instead
    of returning nothing.
    """

    empty_value: Any = ""
    """What the column holds when there is no secret."""

    def __init__(self, *args, context: str, was_plain_text: bool = False, **kwargs):
        """
        :param context: Binds the stored values to this field. It must never
            change, also when the model, field or app is renamed, because the
            values stored with the old context can't be decrypted any more.
        :param was_plain_text: Set on a column that a release stored as plain
            text. It's only encrypted when `BASEROW_ENCRYPT_ALL_SECRETS` is on,
            so that release can still run next to this one or be restored. A
            new column never needs it.
        """

        self.context = context
        self.was_plain_text = was_plain_text
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        kwargs["context"] = self.context
        if self.was_plain_text:
            kwargs["was_plain_text"] = True
        return name, path, args, kwargs

    def raw_field(self) -> models.Field:
        """:return: The field that reads and writes the stored value as is."""

        raise NotImplementedError()

    def map_secrets(self, value: Any, convert: Callable[[str], str]) -> Any:
        """
        :param value: A value of this field, stored or decrypted.
        :param convert: Called with every secret in it that isn't empty.
        :return: A copy of the value with the converted secrets.
        """

        raise NotImplementedError()

    def may_hold_plain_text(self, column: str) -> models.Q:
        """
        :param column: The name the stored value is selected as.
        :return: A filter for the rows that may still hold a secret as plain text.
        """

        raise NotImplementedError()

    def stored_value(self, value: Any) -> models.Value:
        """
        :param value: The value as it's stored, with its secrets already encrypted.
        :return: An expression that writes it without encrypting it again.
        """

        return models.Value(value, output_field=self.raw_field())

    @property
    def writes_plain_text(self) -> bool:
        """Whether new values are still stored as plain text."""

        return self.was_plain_text and not settings.BASEROW_ENCRYPT_ALL_SECRETS

    def check(self, **kwargs):
        errors = super().check(**kwargs)
        if self.unique or self.db_index:
            errors.append(
                checks.Error(
                    f"{type(self).__name__} can't be unique or indexed.",
                    obj=self,
                    id="baserow.E001",
                )
            )
        return errors

    def get_lookup(self, lookup_name):
        if lookup_name not in self.allowed_lookups:
            return None
        return super().get_lookup(lookup_name)

    def get_transform(self, lookup_name):
        return None

    def _encrypt(self, secret: str) -> str:
        from baserow.core.encryption import encrypt, is_encrypted

        if isinstance(secret, UndecryptableSecret):
            return secret.stored
        # A pasted ciphertext stored as is would be decrypted by the next read.
        if self.writes_plain_text and not is_encrypted(secret):
            return secret
        return encrypt(secret, self.context)

    def _decrypt(self, stored: str) -> str:
        from baserow.core.encryption import DecryptionError, decrypt, is_encrypted

        if isinstance(stored, UndecryptableSecret) or not is_encrypted(stored):
            return stored
        try:
            return decrypt(stored, self.context)
        except DecryptionError as exc:
            _warn_about_unreadable_secret(str(exc))
            return UndecryptableSecret(stored)

    def get_prep_value(self, value):
        # Skips the field's own get_prep_value, which may go through to_python.
        value = models.Field.get_prep_value(self, value)
        return self.map_secrets(value, self._encrypt)

    def to_python(self, value):
        # Dumps hold what `value_to_string` wrote, which would be encrypted twice.
        if isinstance(value, UndecryptableSecret):
            return value
        return self.map_secrets(super().to_python(value), self._decrypt)

    def clean(self, value, model_instance):
        # `to_python` would decrypt a ciphertext that a user entered as their secret.
        if not is_unreadable_secret(value):
            self.validate(value, model_instance)
            self.run_validators(value)
        return value

    def value_to_string(self, obj):
        # Serialized dumps hold the secret the way the column does.
        return self.get_prep_value(self.value_from_object(obj))


class EncryptedTextField(EncryptedFieldMixin, models.TextField):
    """A text that is a secret as a whole, encrypted at rest."""

    def raw_field(self) -> models.Field:
        return models.TextField()

    def map_secrets(self, value: Any, convert: Callable[[str], str]) -> Any:
        if value is None or isinstance(value, str) and not value:
            return value
        return convert(value if isinstance(value, str) else str(value))

    def may_hold_plain_text(self, column: str) -> models.Q:
        from baserow.core.encryption import ENCRYPTED_PREFIX_PATTERN

        return ~models.Q(**{f"{column}__regex": ENCRYPTED_PREFIX_PATTERN})

    def from_db_value(self, value, expression, connection):
        return self.map_secrets(value, self._decrypt)


class EncryptedJSONField(EncryptedFieldMixin, models.JSONField):
    """
    JSON settings that hold secrets. Every string in it is encrypted at rest,
    except under the keys that are known to hold none, so a setting nobody
    listed is never stored in clear by mistake.
    """

    allowed_lookups = ("isnull", "has_key", "has_keys", "has_any_keys")
    empty_value = {}

    def __init__(self, *args, plain_keys: Iterable[str] = (), **kwargs):
        """
        :param plain_keys: The keys, at any depth, whose values aren't secrets.
            A key can't be added once values are stored: the encrypted ones would
            be read as they are.
        """

        self.plain_keys = frozenset(plain_keys)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        kwargs["plain_keys"] = sorted(self.plain_keys)
        return name, path, args, kwargs

    def raw_field(self) -> models.Field:
        return models.JSONField()

    def may_hold_plain_text(self, column: str) -> models.Q:
        # Its secrets can be at any depth, next to plain values.
        return models.Q()

    def map_secrets(self, value: Any, convert: Callable[[str], str]) -> Any:
        if isinstance(value, dict):
            return {
                key: item if key in self.plain_keys else self.map_secrets(item, convert)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self.map_secrets(item, convert) for item in value]
        if isinstance(value, str) and value:
            return convert(value)
        return value

    def from_db_value(self, value, expression, connection):
        value = super().from_db_value(value, expression, connection)
        return self.map_secrets(value, self._decrypt)
