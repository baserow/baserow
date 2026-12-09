from django.conf import settings
from django.db import models

from baserow.core.fields import EncryptedTextField
from baserow.core.formula.field import FormulaField
from baserow.core.integrations.models import Integration
from baserow.core.postgresql import connection as postgresql_connection
from baserow.core.services.models import Service


class PostgreSQLIntegration(Integration):
    """
    Integration that stores the connection to a PostgreSQL database. Services use
    it to read and write the rows of the database's tables.
    """

    host = models.CharField(
        max_length=255,
        help_text="The PostgreSQL server hostname or IP address.",
    )
    port = models.PositiveIntegerField(
        default=postgresql_connection.DEFAULT_PORT,
        help_text="The PostgreSQL server port.",
    )
    database = models.CharField(
        max_length=255,
        help_text="The name of the database to connect to.",
    )
    username = models.CharField(
        max_length=255,
        help_text="The user to connect as.",
    )
    password = EncryptedTextField(
        context="integrations.postgresqlintegration.password",
        blank=True,
        default="",
        help_text="The password of the user.",
    )
    sslmode = models.CharField(
        max_length=12,
        default=postgresql_connection.DEFAULT_SSLMODE,
        choices=postgresql_connection.SSLMODE_CHOICES,
        help_text="How the connection uses SSL, as libpq's `sslmode`.",
    )

    def get_connection_config(self) -> postgresql_connection.PostgreSQLConnectionConfig:
        """
        :return: The settings to connect with, for `postgresql_cursor`.
        """

        return postgresql_connection.PostgreSQLConnectionConfig(
            host=self.host,
            port=self.port,
            database=self.database,
            username=self.username,
            password=self.password,
            sslmode=self.sslmode,
            allow_private_address=settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS,
        )


class PostgreSQLQueryService(Service):
    """
    A read-only SQL query run against the database of a PostgreSQL integration.
    It returns one row, or a page of its rows.
    """

    query = models.TextField(
        blank=True,
        default="",
        help_text="The SELECT query to run. Parameters are written as `:name`.",
    )
    returns_list = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether the query returns a list of rows instead of one row.",
    )
    columns = models.JSONField(
        null=True,
        default=None,
        help_text="The name and type OID of each column the query returns, as "
        "found when it was last saved. Null when they couldn't be found.",
    )
    columns_error = models.TextField(
        blank=True,
        default="",
        db_default="",
        help_text="Why the columns couldn't be found when the query was saved.",
    )


class PostgreSQLQueryParameter(models.Model):
    """
    A value of a PostgreSQL query, bound to the query as `:key` and never written
    into its SQL.
    """

    service = models.ForeignKey(
        PostgreSQLQueryService, on_delete=models.CASCADE, related_name="parameters"
    )
    key = models.CharField(max_length=63, help_text="The name of the parameter.")
    value = FormulaField(blank=True, help_text="The value of the parameter.")

    class Meta:
        ordering = ("id",)
