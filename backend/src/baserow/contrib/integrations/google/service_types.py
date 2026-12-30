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
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import DispatchTypes, ServiceType
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict

from .models import GoogleGmailSendEmailService
from .providers import GMAIL_SEND_SCOPE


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
        response = self.request_as_account(
            service,
            "POST",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            json={"raw": raw},
        )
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
        """
        Extract Google's reason code for the shared transport error mapper.

        Google gives it in `error.errors[].reason` (e.g. `accessNotConfigured`) and, in
        the newer shape, in `error.details[].reason` (e.g. `SERVICE_DISABLED`); a
        disabled Gmail API sends both. `errors` is read first, `details` entries
        without a reason (help links, localized messages) are skipped, and an
        unexpected body gives an empty string.
        """

        try:
            payload = response.json()
        except ValueError:
            return ""
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        if not isinstance(error, dict):
            return ""
        for key in ("errors", "details"):
            entries = error.get(key, [])
            for detail in entries if isinstance(entries, list) else []:
                if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
                    return detail["reason"]
        return ""

    def api_error_exception(self, exc):
        """
        Classify a disabled Gmail API, Gmail quotas and invalid messages alongside
        the shared HTTP errors. Google's own message is never shown because it can
        repeat what was sent.
        """

        if exc.status_code == 403 and exc.code in {
            "accessNotConfigured",
            "SERVICE_DISABLED",
        }:
            return RemoteRefusedDispatchException(
                "The Gmail API isn't enabled for the Google app this integration "
                "signs in through. Enable it in that app's Google Cloud project, "
                "then try again."
            )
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
        """Budget for token refresh, sending, and a late watchdog interruption."""
        # Shared OAuth gives refresh and sending two timeouts in all. Allow one
        # more operation timeout for a read still waiting when the watchdog's
        # deadline hang-up lands late, as for the other external services.
        return API_OPERATION_TIMEOUT_SECONDS * 3
