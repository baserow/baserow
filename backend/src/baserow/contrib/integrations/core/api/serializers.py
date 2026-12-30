import re

from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.core.constants import (
    DISALLOWED_WORKFLOW_RESPONSE_HEADERS,
)
from baserow.contrib.integrations.core.models import (
    CoreResponseHeader,
    HTTPFormData,
    HTTPHeader,
    HTTPQueryParam,
)
from baserow.core.formula.serializers import FormulaSerializerField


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
