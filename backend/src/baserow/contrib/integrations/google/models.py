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


class GoogleDriveListFilesService(Service):
    folder_id = FormulaField(blank=True)
    drive_id = FormulaField(blank=True)
    mime_type = FormulaField(blank=True)
    search = FormulaField(blank=True)
    page_token = FormulaField(blank=True)


class GoogleDriveGetFileService(Service):
    file_id = FormulaField(blank=True)


class GoogleDriveDownloadFileService(Service):
    file_id = FormulaField(blank=True)


class GoogleDriveExportFileService(Service):
    file_id = FormulaField(blank=True)


class GoogleDriveUploadFileService(Service):
    file = FormulaField(blank=True)
    name = FormulaField(blank=True)
    folder_id = FormulaField(blank=True)


class GoogleDriveCopyFileService(Service):
    file_id = FormulaField(blank=True)
    name = FormulaField(blank=True)
    folder_id = FormulaField(blank=True)


class GoogleDriveCreateFolderService(Service):
    name = FormulaField(blank=True)
    folder_id = FormulaField(blank=True)


class GoogleDriveTriggerService(Service):
    folder_id = models.CharField(max_length=255, blank=True, default="")
    file_id = models.CharField(max_length=255, blank=True, default="")
    drive_id = models.CharField(max_length=255, blank=True, default="")
    mime_type = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        abstract = True


class GoogleDriveNewFileService(GoogleDriveTriggerService): ...


class GoogleDriveUpdatedFileService(GoogleDriveTriggerService): ...


class GoogleDriveSubscription(models.Model):
    """Private polling state, never serialized or cloned with a service."""

    service = models.OneToOneField(Service, on_delete=models.CASCADE)
    generation = models.PositiveIntegerField()
    baseline = models.DateTimeField(null=True)
    cursor = models.TextField(blank=True)
    due = models.DateTimeField(db_index=True)
    failures = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)


class GoogleDriveObservation(models.Model):
    subscription = models.ForeignKey(GoogleDriveSubscription, on_delete=models.CASCADE)
    file_id = models.CharField(max_length=255)
    version = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["subscription", "file_id"], name="drive_subscription_file"
            )
        ]
