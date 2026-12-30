from django.db import models

from baserow.contrib.integrations.oauth_account.models import (
    OAuthAccountIntegrationMixin,
)
from baserow.core.fields import EncryptedTextField
from baserow.core.formula.field import FormulaField
from baserow.core.integrations.models import Integration
from baserow.core.services.models import Service


class GoogleIntegration(OAuthAccountIntegrationMixin, Integration):
    """Keep account tokens bound to the OAuth client used when signing in."""

    client_mode = models.CharField(
        max_length=16,
        choices=[("default", "Baserow"), ("custom", "Custom")],
        default="custom",
        db_default="custom",
    )
    client_id = models.CharField(max_length=2000, blank=True, default="", db_default="")
    client_secret = EncryptedTextField(
        context="integrations.google.client_secret",
        blank=True,
        default="",
        db_default="",
    )
    access_token = EncryptedTextField(
        context="integrations.google.access_token",
        blank=True,
        default="",
        db_default="",
    )
    refresh_token = EncryptedTextField(
        context="integrations.google.refresh_token",
        blank=True,
        default="",
        db_default="",
    )
    connected_client = models.CharField(
        max_length=64, blank=True, default="", db_default=""
    )
    extra_connection_fields = ("connected_client",)

    @property
    def connected(self):
        """Require both stored credentials and an unchanged OAuth client fingerprint."""
        from .providers import GoogleOAuthProvider

        client = GoogleOAuthProvider().get_client(self)
        return bool(
            super().connected and client and self.connected_client == client.fingerprint
        )

    @classmethod
    def get_cleared_token_values(cls):
        return {**super().get_cleared_token_values(), "connected_client": ""}


class GoogleGmailSendEmailService(Service):
    to_emails = FormulaField(help_text="Recipient email addresses.")
    cc_emails = FormulaField(blank=True, help_text="CC email addresses.")
    bcc_emails = FormulaField(blank=True, help_text="BCC email addresses.")
    subject = FormulaField(help_text="The email subject.")
    body = FormulaField(help_text="The email body.")
    body_type = models.CharField(
        max_length=10,
        choices=[("plain", "Plain text"), ("html", "HTML")],
        default="plain",
    )


class GoogleSheetsCreateSpreadsheetService(Service):
    title = FormulaField(blank=True)


class GoogleSheetsGetSpreadsheetService(Service):
    spreadsheet = FormulaField(blank=True)


class GoogleSheetsListWorksheetsService(Service):
    spreadsheet = FormulaField(blank=True)


class GoogleSheetsCreateWorksheetService(Service):
    spreadsheet = FormulaField(blank=True)
    title = FormulaField(blank=True)


class GoogleSheetsRenameWorksheetService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet_id = FormulaField(blank=True)
    title = FormulaField(blank=True)


class GoogleSheetsDeleteWorksheetService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet_id = FormulaField(blank=True)


class GoogleSheetsReadRangeService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    cell_range = FormulaField(blank=True)
    value_render_option = models.CharField(
        max_length=32, default="FORMATTED_VALUE", db_default="FORMATTED_VALUE"
    )
    date_time_render_option = models.CharField(
        max_length=32, default="SERIAL_NUMBER", db_default="SERIAL_NUMBER"
    )


class GoogleSheetsListRowsService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    start_row = FormulaField(blank=True)
    limit = FormulaField(blank=True)
    last_column = FormulaField(blank=True)
    value_render_option = models.CharField(
        max_length=32, default="FORMATTED_VALUE", db_default="FORMATTED_VALUE"
    )
    date_time_render_option = models.CharField(
        max_length=32, default="SERIAL_NUMBER", db_default="SERIAL_NUMBER"
    )
    headers = models.BooleanField(default=False, db_default=False)


class GoogleSheetsFindRowsService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    start_row = FormulaField(blank=True)
    limit = FormulaField(blank=True)
    last_column = FormulaField(blank=True)
    match_column = FormulaField(blank=True)
    match_value = FormulaField(blank=True)
    value_render_option = models.CharField(
        max_length=32, default="FORMATTED_VALUE", db_default="FORMATTED_VALUE"
    )
    date_time_render_option = models.CharField(
        max_length=32, default="SERIAL_NUMBER", db_default="SERIAL_NUMBER"
    )
    headers = models.BooleanField(default=False, db_default=False)


class GoogleSheetsAppendRowsService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    cell_range = FormulaField(blank=True)
    values = FormulaField(blank=True)
    value_input_option = models.CharField(
        max_length=16, default="RAW", db_default="RAW"
    )


class GoogleSheetsUpdateRangeService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    cell_range = FormulaField(blank=True)
    values = FormulaField(blank=True)
    value_input_option = models.CharField(
        max_length=16, default="RAW", db_default="RAW"
    )


class GoogleSheetsBatchUpdateValuesService(Service):
    spreadsheet = FormulaField(blank=True)
    data = FormulaField(blank=True)
    value_input_option = models.CharField(
        max_length=16, default="RAW", db_default="RAW"
    )


class GoogleSheetsClearRangeService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet = FormulaField(blank=True)
    cell_range = FormulaField(blank=True)


class GoogleSheetsInsertRowsService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet_id = FormulaField(blank=True)
    start_row = FormulaField(blank=True)
    count = FormulaField(blank=True)


class GoogleSheetsDeleteRowsService(Service):
    spreadsheet = FormulaField(blank=True)
    worksheet_id = FormulaField(blank=True)
    start_row = FormulaField(blank=True)
    count = FormulaField(blank=True)
