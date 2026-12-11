from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from baserow.contrib.integrations.postgresql.models import PostgreSQLQueryParameter
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.postgresql.connection import (
    DEFAULT_PORT,
    DEFAULT_SSLMODE,
    SSLMODE_CHOICES,
)
from baserow.core.postgresql.query import PARAMETER_NAME_PATTERN


class PostgreSQLTestConnectionSerializer(serializers.Serializer):
    server_version = serializers.CharField(
        help_text="The version of the PostgreSQL server that was connected to."
    )


class PostgreSQLConnectionSettingsSerializer(serializers.Serializer):
    host = serializers.CharField(max_length=255, help_text="The server's host.")
    port = serializers.IntegerField(
        min_value=1, max_value=65535, help_text="The server's port."
    )
    database = serializers.CharField(
        max_length=255, help_text="The database to connect to."
    )
    username = serializers.CharField(
        max_length=255, help_text="The user to sign in as."
    )
    password = serializers.CharField(
        allow_blank=True,
        trim_whitespace=False,
        help_text="The user's password.",
    )
    sslmode = serializers.ChoiceField(
        choices=SSLMODE_CHOICES, help_text="How the connection uses SSL."
    )


class PostgreSQLTestIntegrationConnectionRequestSerializer(
    PostgreSQLConnectionSettingsSerializer
):
    """
    Settings to try instead of the saved ones. Each is optional: a missing one
    is the saved one, and so is a blank password.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False


class PostgreSQLTestUnsavedConnectionRequestSerializer(
    PostgreSQLConnectionSettingsSerializer
):
    application_id = serializers.IntegerField(
        help_text="The application the integration would be created in."
    )
    port = serializers.IntegerField(
        min_value=1,
        max_value=65535,
        default=DEFAULT_PORT,
        help_text="The server's port.",
    )
    password = serializers.CharField(
        allow_blank=True,
        trim_whitespace=False,
        default="",
        help_text="The user's password.",
    )
    sslmode = serializers.ChoiceField(
        choices=SSLMODE_CHOICES,
        default=DEFAULT_SSLMODE,
        help_text="How the connection uses SSL.",
    )


def validate_postgresql_parameter_name(value):
    if not PARAMETER_NAME_PATTERN.match(value):
        raise ValidationError(
            "The name must start with a letter or an underscore, and contain only "
            "letters, digits and underscores."
        )
    return value


class PostgreSQLQueryParameterSerializer(serializers.ModelSerializer):
    """
    Serializer for the PostgreSQLQueryParameter model.
    """

    key = serializers.CharField(
        max_length=63, validators=[validate_postgresql_parameter_name]
    )
    value = FormulaSerializerField()

    class Meta:
        model = PostgreSQLQueryParameter
        fields = ["id", "key", "value"]
