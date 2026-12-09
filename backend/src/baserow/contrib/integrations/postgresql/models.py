from django.conf import settings
from django.db import models

from baserow.core.fields import EncryptedTextField
from baserow.core.integrations.models import Integration
from baserow.core.postgresql import connection as postgresql_connection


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
