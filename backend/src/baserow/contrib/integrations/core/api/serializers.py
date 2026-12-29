import re
from typing import Any

from django.conf import settings

from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.core.constants import (
    DISALLOWED_WORKFLOW_RESPONSE_HEADERS,
    INBOUND_EMAIL_SAMPLE,
)
from baserow.contrib.integrations.core.models import (
    CoreResponseHeader,
    HTTPFormData,
    HTTPHeader,
    HTTPQueryParam,
)
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.services.serializers import SampleEventSerializer


def validate_storable_text(value: Any) -> None:
    """
    :param value: A JSON value.
    :raises ValidationError: When a text or key in it can't be stored or encoded.
    """

    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending += [*item.keys(), *item.values()]
        elif isinstance(item, list):
            pending += item
        elif isinstance(item, str) and re.search(r"[\x00\ud800-\udfff]", item):
            raise ValidationError(
                "Text can't contain null characters or lone surrogates."
            )


def validate_form_data_key(value):
    valid_key_regex = re.compile(r"^[a-zA-Z0-9\-_.]+$")

    if not valid_key_regex.match(value):
        raise ValidationError(
            "The name must contain only alphanumeric characters, dashes, point, "
            "or underscores."
        )
    return value


def validate_param_or_header_name(value):
    valid_name_regex = re.compile(r"^[a-zA-Z0-9-_]+$")

    if not valid_name_regex.match(value):
        raise ValidationError(
            "The name must contain only alphanumeric characters, dashes, or underscores."
        )

    if value[0] == "-" or value[0] == "_":
        raise ValidationError("The name must not start with a dash or an underscore.")

    return value


def validate_workflow_response_header_name(value):
    validate_param_or_header_name(value)

    if value.lower() in DISALLOWED_WORKFLOW_RESPONSE_HEADERS:
        raise ValidationError(
            "This response header cannot be used because it can modify browser "
            "state for the shared Baserow origin."
        )

    return value


class HTTPFormDataSerializer(serializers.ModelSerializer):
    """
    Serializer for the Form data model.
    """

    key = serializers.CharField(
        allow_blank=True,
        max_length=255,
        validators=[validate_form_data_key],
        help_text="The name of the form field: letters, digits, dashes, dots and "
        "underscores only.",
    )
    value = FormulaSerializerField(help_text="The value of the form field.")

    class Meta:
        model = HTTPFormData
        fields = ["id", "key", "value"]


class HTTPHeaderSerializer(serializers.ModelSerializer):
    """
    Serializer for the HTTPHeader model.
    """

    key = serializers.CharField(
        allow_blank=True,
        max_length=255,
        validators=[validate_param_or_header_name],
        help_text="The name of the header, such as `Authorization`: letters, digits, "
        "dashes and underscores only, starting with a letter or digit.",
    )
    value = FormulaSerializerField(help_text="The value of the header.")

    class Meta:
        model = HTTPHeader
        fields = ["id", "key", "value"]


class HTTPQueryParamSerializer(serializers.ModelSerializer):
    """
    Serializer for the HTTPQueryParam model.
    """

    key = serializers.CharField(
        allow_blank=True,
        max_length=255,
        validators=[validate_param_or_header_name],
        help_text="The name of the query parameter: letters, digits, dashes "
        "and underscores only, starting with a letter or digit.",
    )
    value = FormulaSerializerField(help_text="The value of the query parameter.")

    class Meta:
        model = HTTPQueryParam
        fields = ["id", "key", "value"]


class CoreResponseHeaderSerializer(serializers.ModelSerializer):
    """
    Serializer for the CoreResponseHeader model.
    """

    key = serializers.CharField(
        allow_blank=True,
        max_length=255,
        validators=[validate_workflow_response_header_name],
    )
    value = FormulaSerializerField()

    class Meta:
        model = CoreResponseHeader
        fields = ["id", "key", "value"]


class HTTPTriggerSampleEventSerializer(SampleEventSerializer):
    method = serializers.ChoiceField(
        choices=["GET", "POST", "PUT", "PATCH", "DELETE"],
        default="POST",
        help_text="The method of the request.",
    )
    body = serializers.JSONField(
        default=dict,
        validators=[validate_storable_text],
        help_text="The JSON body of the request.",
    )
    query_params = serializers.DictField(
        child=serializers.CharField(allow_blank=True, trim_whitespace=False),
        default=dict,
        validators=[validate_storable_text],
        help_text="The query parameters of the request.",
    )
    headers = serializers.DictField(
        child=serializers.CharField(allow_blank=True, trim_whitespace=False),
        default=dict,
        validators=[validate_storable_text],
        help_text="The headers of the request.",
    )

    @property
    def max_bytes(self) -> int:
        """As many as the body of a real request."""

        return settings.AUTOMATION_HTTP_TRIGGER_MAX_BODY_SIZE_BYTES


class InboundEmailSampleEventSerializer(SampleEventSerializer):
    from_name = serializers.CharField(
        allow_blank=True,
        default=INBOUND_EMAIL_SAMPLE["from_name"],
        help_text="The name of the sender.",
    )
    from_address = serializers.EmailField(
        default=INBOUND_EMAIL_SAMPLE["from_address"],
        help_text="The email address of the sender.",
    )
    subject = serializers.CharField(
        allow_blank=True,
        default=INBOUND_EMAIL_SAMPLE["subject"],
        help_text="The subject of the email.",
    )
    text = serializers.CharField(
        allow_blank=True,
        trim_whitespace=False,
        default=INBOUND_EMAIL_SAMPLE["text"],
        help_text="The text of the email.",
    )
