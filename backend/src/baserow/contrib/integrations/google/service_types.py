import base64
from email.message import EmailMessage
from email.policy import SMTP

from django.utils.translation import gettext as _

from rest_framework import serializers

from baserow.contrib.integrations.oauth_account.service_types import (
    API_OPERATION_TIMEOUT_SECONDS,
    OAuthAccountServiceTypeMixin,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.validator import ensure_array, ensure_email, ensure_string
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import DispatchTypes, ServiceType
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict
from baserow_isolated_runner.protocol import CALL_TIMEOUT, RunnerError

from .isolated_functions import GmailPrepareSend
from .models import GoogleGmailSendEmailService
from .providers import GMAIL_SEND_SCOPE

GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


class GoogleGmailSendEmailServiceType(OAuthAccountServiceTypeMixin, ServiceType):
    """Send Gmail messages using the connected account and shared OAuth transport."""

    class SerializedDict(ServiceDict):
        to_emails: dict
        cc_emails: dict
        bcc_emails: dict
        subject: dict
        body: dict
        body_type: str

    type = "google_gmail_send_email"
    model_class = GoogleGmailSendEmailService
    dispatch_types = [DispatchTypes.ACTION]
    integration_type = "google"
    required_scopes = [GMAIL_SEND_SCOPE]
    permission_description = "send Gmail messages"
    simple_formula_fields = ["to_emails", "cc_emails", "bcc_emails", "subject", "body"]
    sensitive_fields = simple_formula_fields
    allowed_fields = ["integration_id", *simple_formula_fields, "body_type"]
    serializer_field_names = allowed_fields
    public_serializer_field_names = ["integration_id"]

    @property
    def serializer_field_overrides(self):
        """Expose composer formulas and validate the supported MIME body types."""
        return {
            "integration_id": serializers.IntegerField(required=False, allow_null=True),
            **{name: FormulaSerializerField() for name in self.simple_formula_fields},
            "body_type": serializers.ChoiceField(
                choices=["plain", "html"], default="plain", required=False
            ),
        }

    @property
    def public_serializer_field_overrides(self):
        """Keep the integration reference while hiding private composer formulas."""
        return {"integration_id": self.serializer_field_overrides["integration_id"]}

    def formulas_to_resolve(self, service):
        """Use the same recipient resolution and validation as SMTP actions."""
        return [
            FormulaToResolve(
                name,
                getattr(service, name),
                (lambda value: [ensure_email(email) for email in ensure_array(value)])
                if name.endswith("_emails")
                else ensure_string,
                f'property "{name}"',
            )
            for name in self.simple_formula_fields
        ]

    def prepare_gmail_send(self, raw):
        """Validate the entire offline template before adding any private data."""
        try:
            template = GmailPrepareSend.run()
        except RunnerError:
            raise RuntimeDispatchException(
                "Gmail request preparation failed."
            ) from None
        if template != {
            "method": "POST",
            "url": GMAIL_SEND_URL + "?alt=json",
            "headers": {
                "accept": "application/json",
                "content-type": "application/json",
            },
            "body": {"raw": "PLACEHOLDER"},
        }:
            raise RuntimeDispatchException("Gmail request preparation failed.")
        template["body"]["raw"] = raw
        return (
            template["method"],
            template["url"],
            {"headers": template["headers"], "json": template["body"]},
        )

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """
        Compose and send a message as the integration's connected Google account.

        Recipients and content must already be resolved and validated by the
        formula pipeline. Header and MIME errors are rejected before sending.
        A network failure is not retried here: Google may already have sent the
        message even when no response reached Baserow.

        :return: Google's message and thread IDs for downstream formulas.
        :raises ServiceImproperlyConfiguredDispatchException: For a missing or
            incompatible integration.
        :raises InvalidContextContentDispatchException: For empty recipients or
            invalid message content.
        :raises RemoteRefusedDispatchException: When the send response is invalid.
        """
        integration = self.get_oauth_integration(service)
        if not feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=integration.connected_by
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "Google integrations are disabled."
            )
        if not resolved_values["to_emails"]:
            raise InvalidContextContentDispatchException(
                "At least one recipient email is required."
            )
        sender = integration.account_email
        message = EmailMessage(policy=SMTP)
        try:
            message["From"] = sender
            message["Subject"] = resolved_values["subject"]
            for header, field in (
                ("To", "to_emails"),
                ("Cc", "cc_emails"),
                ("Bcc", "bcc_emails"),
            ):
                if resolved_values[field]:
                    message[header] = ", ".join(resolved_values[field])
            message.set_content(resolved_values["body"], subtype=service.body_type)
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        except (ValueError, TypeError):
            raise InvalidContextContentDispatchException(
                "Invalid email headers or body."
            ) from None
        method, url, kwargs = self.prepare_gmail_send(raw)
        response = self.request_as_account(service, method, url, **kwargs)
        try:
            data = response.json()
        except ValueError:
            raise RemoteRefusedDispatchException(
                "Gmail returned an invalid send response."
            ) from None
        if (
            response.status_code != 200
            or not isinstance(data, dict)
            or not isinstance(data.get("id"), str)
            or not isinstance(data.get("threadId"), str)
        ):
            raise RemoteRefusedDispatchException(
                "Gmail returned an invalid send response."
            )
        return {"id": data["id"], "threadId": data["threadId"]}

    def get_api_error_code(self, response):
        """Extract Gmail reason codes for the shared transport error mapper."""
        try:
            payload = response.json()
        except ValueError:
            return ""
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        errors = error.get("errors", []) if isinstance(error, dict) else []
        for detail in errors if isinstance(errors, list) else []:
            if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
                return detail["reason"]
        return ""

    def api_error_exception(self, exc):
        """Classify Gmail quotas and invalid messages alongside shared HTTP errors."""
        if exc.status_code == 403 and exc.code in {
            "rateLimitExceeded",
            "userRateLimitExceeded",
            "dailyLimitExceeded",
        }:
            return RemoteBusyDispatchException("The Gmail sending quota was exceeded.")
        if exc.status_code == 400:
            return RemoteRefusedDispatchException(
                "Gmail rejected the message or its recipients."
            )
        return super().api_error_exception(exc)

    def dispatch_transform(self, data):
        return DispatchResult(data=data)

    def get_schema_name(self, service):
        return f"GoogleGmailSendEmail{service.id}Schema"

    def generate_schema(self, service, allowed_fields=None):
        """Describe the exact result available to formulas after sending."""
        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": {
                name: {
                    "type": "string",
                    "title": title,
                    "examples": ["18f0a1b2c3d4e5f6"],
                }
                for name, title in [
                    ("id", _("Message ID")),
                    ("threadId", _("Thread ID")),
                ]
                if allowed_fields is None or name in allowed_fields
            },
        }

    def max_dispatch_seconds(self, service: GoogleGmailSendEmailService) -> int:
        """Budget for SDK preparation, token refresh, sending and a late watchdog."""
        # Shared OAuth gives refresh and sending two timeouts in all. Allow one
        # more operation timeout for a read still waiting when the watchdog's
        # deadline hang-up lands late, as for the other external services.
        return API_OPERATION_TIMEOUT_SECONDS * 3 + CALL_TIMEOUT
