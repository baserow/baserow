from typing import Any, Dict, Optional

from django.contrib.auth.models import AbstractUser

from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.core.constants import HTTP_AUTH_TYPE
from baserow.contrib.integrations.core.http_auth import (
    RE_HEADER_NAME,
    normalize_base_url,
)
from baserow.contrib.integrations.core.models import (
    HTTPAuthIntegration,
    SMTPIntegration,
)
from baserow.core.integrations.registries import IntegrationType
from baserow.core.integrations.types import IntegrationDict


class SMTPIntegrationType(IntegrationType):
    type = "smtp"
    model_class = SMTPIntegration

    class SerializedDict(IntegrationDict):
        host: str
        port: int
        use_tls: bool
        use_ssl: bool
        username: str
        password: str

    serializer_field_names = [
        "host",
        "port",
        "use_tls",
        "use_ssl",
        "username",
        "password",
    ]
    allowed_fields = ["host", "port", "use_tls", "use_ssl", "username", "password"]
    sensitive_fields = ["host", "port", "use_tls", "use_ssl", "username", "password"]
    secret_fields = ["password"]
    # Changing where the request goes, or downgrading it to plaintext, would
    # send the stored password somewhere its owner never agreed to.
    secret_field_dependencies = {"password": ["host", "port", "use_tls", "use_ssl"]}

    request_serializer_field_names = [
        "host",
        "port",
        "use_tls",
        "use_ssl",
        "username",
        "password",
    ]
    request_serializer_field_overrides = {}
    serializer_field_extra_kwargs = {
        "password": {
            "help_text": "The SMTP password. Write-only: it is never returned, "
            "see `has_password`. Omit it to keep the stored password; send an "
            "empty string or null to clear it."
        }
    }

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        application: Optional[Any] = None,
        instance: Optional[SMTPIntegration] = None,
    ) -> Dict[str, Any]:
        """
        STARTTLS and implicit SSL/TLS are two ways of encrypting the same
        connection, so only one can be on. Turning one on turns the other off,
        which keeps a partial update from leaving both enabled.
        """

        if values.get("use_tls") and values.get("use_ssl"):
            raise ValidationError(
                {"use_ssl": "`use_tls` and `use_ssl` can't both be enabled."},
                code="invalid",
            )
        if values.get("use_ssl"):
            values["use_tls"] = False
        elif values.get("use_tls"):
            values["use_ssl"] = False

        return super().prepare_values(
            values, user, application=application, instance=instance
        )

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        **kwargs,
    ) -> Any:
        if prop_name == "host":
            return value if value is not None else ""
        if prop_name == "port":
            return value if value is not None else 587
        if prop_name == "use_tls":
            return value if value is not None else True
        if prop_name == "use_ssl":
            return value if value is not None else False
        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)


class HTTPAuthIntegrationType(IntegrationType):
    """
    Keeps the key of an API for the HTTP request action and the HTTP data
    source. The key is write-only, and only ever sent to the base URL.
    """

    type = "http_auth"
    model_class = HTTPAuthIntegration

    class SerializedDict(IntegrationDict):
        base_url: str
        auth_type: str
        scheme: str
        key_name: str
        username: str
        key_as_username: bool
        basic_password: str
        key: str

    serializer_field_names = [
        "base_url",
        "auth_type",
        "scheme",
        "key_name",
        "username",
        "key_as_username",
        "basic_password",
        "key",
    ]
    allowed_fields = [
        "base_url",
        "auth_type",
        "scheme",
        "key_name",
        "username",
        "key_as_username",
        "basic_password",
        "key",
    ]
    request_serializer_field_names = [
        "base_url",
        "auth_type",
        "scheme",
        "key_name",
        "username",
        "key_as_username",
        "basic_password",
        "key",
    ]
    request_serializer_field_overrides = {}
    # Only the key is left out of exports and templates: the rest says what an
    # imported integration needs, and the key is entered again.
    sensitive_fields = ["key"]
    secret_fields = ["key"]
    # A stored key can't be sent somewhere else, or in another place of the
    # request, without being entered again.
    secret_field_dependencies = {"key": ["base_url", "auth_type", "key_name"]}
    serializer_field_extra_kwargs = {
        "key": {
            "help_text": "The key, token or, for basic auth, the password. "
            "Write-only: it is never returned, see `has_key`. Omit it to keep "
            "the stored key; send an empty string or null to clear it."
        }
    }

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        application: Optional[Any] = None,
        instance: Optional[HTTPAuthIntegration] = None,
    ) -> Dict[str, Any]:
        """
        Checks the base URL, and that the header or query parameter the key goes
        in has a name it can be sent under.
        """

        if "base_url" in values:
            try:
                values["base_url"] = normalize_base_url(values["base_url"])
            except ValueError as exc:
                raise ValidationError({"base_url": str(exc)}, code="invalid") from exc

        def current(name, default):
            if name in values:
                return values[name]
            return getattr(instance, name, default) if instance else default

        auth_type = current("auth_type", HTTP_AUTH_TYPE.BEARER)
        if "key_name" in values:
            values["key_name"] = (values["key_name"] or "").strip()
        name = current("key_name", "")

        needs_name = auth_type in (HTTP_AUTH_TYPE.HEADER, HTTP_AUTH_TYPE.QUERY)
        if needs_name and not name and ("auth_type" in values or "key_name" in values):
            raise ValidationError(
                {"key_name": "A name is required for this authentication type."},
                code="required",
            )
        if (
            auth_type == HTTP_AUTH_TYPE.HEADER
            and name
            and not RE_HEADER_NAME.match(name)
        ):
            raise ValidationError(
                {
                    "key_name": "The header name contains characters that aren't allowed."
                },
                code="invalid",
            )

        if "scheme" in values:
            values["scheme"] = (values["scheme"] or "").strip()
            if values["scheme"] and not RE_HEADER_NAME.match(values["scheme"]):
                raise ValidationError(
                    {
                        "scheme": "The scheme can only be one word, like Bearer or Token."
                    },
                    code="invalid",
                )

        if "key" in values and values["key"] is None:
            values["key"] = ""

        for field in ("key", "username", "basic_password"):
            value = values.get(field) or ""
            if any(c in value for c in "\r\n\0"):
                raise ValidationError(
                    {field: "Line breaks aren't allowed."}, code="invalid"
                )
        if ":" in (values.get("username") or ""):
            raise ValidationError(
                {"username": "The username can't contain a colon."}, code="invalid"
            )
        # Basic auth separates the username from the password with a colon.
        if current("key_as_username", False) and ":" in (current("key", "") or ""):
            raise ValidationError(
                {"key": "A key sent as the username can't contain a colon."},
                code="invalid",
            )

        return super().prepare_values(
            values, user, application=application, instance=instance
        )

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        **kwargs,
    ) -> Any:
        if prop_name in ("base_url", "key_name", "username", "basic_password", "key"):
            return value if value is not None else ""
        if prop_name == "auth_type":
            return value if value is not None else HTTP_AUTH_TYPE.BEARER
        if prop_name == "key_as_username":
            return bool(value)
        if prop_name == "scheme":
            return value if value is not None else "Bearer"
        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)
