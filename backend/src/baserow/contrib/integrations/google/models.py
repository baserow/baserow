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


class GoogleCalendarEventService(Service):
    """Formula-based calendar selection shared by event operations."""

    calendar_id = FormulaField(help_text="Calendar ID; defaults to primary when unset.")

    class Meta:
        abstract = True


class GoogleCalendarEventWriteService(GoogleCalendarEventService):
    """Unset formulas are omitted from event patches; empty values clear fields."""

    summary = FormulaField()
    description = FormulaField()
    start = FormulaField(help_text="RFC3339 timestamp or all-day YYYY-MM-DD date.")
    end = FormulaField(help_text="Exclusive event end.")
    time_zone = FormulaField(help_text="IANA time zone, e.g. Europe/Paris.")
    location = FormulaField()
    attendees = FormulaField(help_text="Array of email addresses; replaces attendees.")
    recurrence = FormulaField(help_text="Array of RFC5545 recurrence lines.")
    all_day = models.BooleanField(default=False, db_default=False)
    send_updates = models.CharField(
        max_length=12,
        default="all",
        db_default="all",
        choices=[
            ("all", "All guests"),
            ("externalOnly", "External guests"),
            ("none", "None"),
        ],
    )

    class Meta:
        abstract = True


class GoogleCalendarCreateEventService(GoogleCalendarEventWriteService): ...


class GoogleCalendarUpdateEventService(GoogleCalendarEventWriteService):
    event_id = FormulaField()


class GoogleCalendarGetEventService(GoogleCalendarEventService):
    event_id = FormulaField()


class GoogleCalendarDeleteEventService(GoogleCalendarEventService):
    event_id = FormulaField()
    send_updates = models.CharField(
        max_length=12,
        default="all",
        db_default="all",
        choices=[
            ("all", "All guests"),
            ("externalOnly", "External guests"),
            ("none", "None"),
        ],
    )


class GoogleCalendarListEventsService(GoogleCalendarEventService):
    time_min = FormulaField()
    time_max = FormulaField()
    page_token = FormulaField()
    page_size = models.PositiveIntegerField(default=100, db_default=100)
    single_events = models.BooleanField(default=True, db_default=True)


class GoogleCalendarListCalendarsService(Service):
    page_token = FormulaField()
    page_size = models.PositiveIntegerField(default=100, db_default=100)
