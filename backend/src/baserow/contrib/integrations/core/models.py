import secrets
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from baserow.contrib.integrations.core.constants import (
    BODY_TYPE,
    CSV_FILE_READER_INPUT_TYPE,
    HTTP_AUTH_TYPE,
    HTTP_METHOD,
    PERIODIC_INTERVAL_CHOICES,
    PERIODIC_TIMEZONE_DEFAULT,
    RESPONSE_BODY_TYPE,
    WAIT_MODE,
    WAIT_TIMEZONE_DEFAULT,
)
from baserow.core.fields import EncryptedTextField
from baserow.core.formula.field import FormulaField
from baserow.core.integrations.models import Integration
from baserow.core.services.models import Service

User = get_user_model()


class SMTPIntegration(Integration):
    """
    Integration that stores SMTP server configuration. Can be used for sending emails.
    """

    host = models.CharField(
        max_length=255,
        help_text="The SMTP server hostname or IP address.",
    )
    port = models.PositiveIntegerField(
        default=587,
        help_text="The SMTP server port.",
    )
    use_tls = models.BooleanField(
        default=True,
        help_text="Whether to upgrade the connection with STARTTLS.",
    )
    use_ssl = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether to connect with implicit SSL/TLS, usually on port 465.",
    )
    username = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="The SMTP username for authentication.",
    )
    password = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="The SMTP password for authentication.",
    )


class HTTPAuthIntegration(Integration):
    """
    Keeps the key an API wants, for the HTTP request action and the HTTP data
    source. The key is only ever sent to `base_url`, added by the server when
    the request goes out, and is never readable once saved.
    """

    base_url = models.CharField(
        max_length=2000,
        default="",
        blank=True,
        help_text="The only address the key is sent to, e.g. "
        "`https://api.example.com/v1`. Request URLs are joined to it.",
    )
    auth_type = models.CharField(
        max_length=10,
        choices=HTTP_AUTH_TYPE.choices,
        default=HTTP_AUTH_TYPE.BEARER,
        help_text="How the key is sent.",
    )
    scheme = models.CharField(
        max_length=64,
        default="Bearer",
        blank=True,
        help_text="What the `Authorization` header says before the key, for the "
        "`bearer` auth type, e.g. `Bearer` or `Token`. Empty sends the key alone.",
    )
    key_name = models.CharField(
        max_length=255,
        default="",
        blank=True,
        help_text="The name of the header or query parameter the key is sent in, "
        "for the `header` and `query` auth types.",
    )
    username = models.CharField(
        max_length=255,
        default="",
        blank=True,
        help_text="The username, for the `basic` auth type, unless the key is it.",
    )
    key_as_username = models.BooleanField(
        default=False,
        help_text="For the `basic` auth type: whether the key is sent as the "
        "username, with `basic_password` as the password, as some APIs expect.",
    )
    basic_password = models.CharField(
        max_length=255,
        default="",
        blank=True,
        help_text="For the `basic` auth type when the key is the username: the "
        "password sent with it, often empty. Not a secret, so it can be read.",
    )
    key = EncryptedTextField(
        context="integrations.httpauthintegration.key",
        blank=True,
        default="",
        help_text="The key, token or, for basic auth, the password.",
    )


def generate_inbound_email_token() -> str:
    """
    Generates a high-entropy token used as the localpart of an inbound email
    address. Lowercase hex keeps the localpart case-insensitivity-safe.
    """

    return secrets.token_hex(16)


class CoreIteratorService(Service):
    """
    A service to iterate over an array of data.
    """

    source = FormulaField(
        help_text="The path of the array.",
    )


class CoreCSVFileReaderService(Service):
    """
    A service to read rows from a CSV file.
    """

    file = FormulaField(
        blank=True,
        help_text="The CSV file to read.",
    )
    csv = FormulaField(
        blank=True,
        help_text="The raw CSV data to read.",
    )
    input_type = models.CharField(
        max_length=32,
        choices=CSV_FILE_READER_INPUT_TYPE.choices,
        default=CSV_FILE_READER_INPUT_TYPE.FILE,
        help_text="Whether the CSV should be read from a file or raw content.",
    )
    separator = models.CharField(
        max_length=1,
        default=",",
        help_text="The character used to separate columns in the CSV file.",
    )
    encoding = models.CharField(
        max_length=32,
        default="utf-8",
        help_text="The character encoding used to decode the CSV file.",
    )
    first_line_is_header = models.BooleanField(
        default=True,
        help_text="Whether the first line of the CSV file contains column names.",
    )


class CoreManualTriggerService(Service):
    """
    A trigger service for workflows that can only be started manually.
    """

    wait_for_response = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether the caller should wait for the workflow response.",
    )
    response_timeout_seconds = models.PositiveSmallIntegerField(
        default=10,
        db_default=10,
        validators=[
            MinValueValidator(1, message="Value cannot be less than 1."),
            MaxValueValidator(
                settings.AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS,
                message="Value exceeds the maximum workflow response timeout.",
            ),
        ],
        help_text="The maximum time to wait for the workflow response in seconds.",
    )


class CoreStartWorkflowService(Service):
    """
    A service for starting an automation workflow.
    """

    workflow = models.ForeignKey(
        "automation.AutomationWorkflow",
        null=True,
        on_delete=models.SET_NULL,
        help_text="The automation workflow to start.",
    )


class CoreResponseService(Service):
    """
    A service for defining the response returned by an automation workflow.
    """

    status_code = FormulaField(
        help_text="The HTTP status code to return.",
    )
    body_type = models.CharField(
        max_length=10,
        choices=RESPONSE_BODY_TYPE.choices,
        default=RESPONSE_BODY_TYPE.EMPTY,
        help_text="The type of response body to return.",
    )
    body = FormulaField(
        blank=True,
        help_text="The response body content.",
    )


class CoreResponseHeader(models.Model):
    """
    Model to store workflow response headers.
    """

    service = models.ForeignKey(
        CoreResponseService,
        on_delete=models.CASCADE,
        related_name="headers",
    )
    key = models.CharField(max_length=255, help_text="The header key.")
    value = FormulaField(blank=True, help_text="The header value.")


class CoreHTTPRequestService(Service):
    """
    A service for handling HTTP requests.
    """

    http_method = models.CharField(
        max_length=10,
        choices=HTTP_METHOD.choices,
        default=HTTP_METHOD.GET,
        help_text="The HTTP method to use for the request (e.g., GET, POST).",
    )
    url = FormulaField(
        blank=True, help_text="The URL to which the HTTP request will be sent."
    )
    body_type = models.CharField(
        max_length=20,
        choices=BODY_TYPE.choices,
        default=BODY_TYPE.NONE,
        help_text="The type of the body content (e.g., JSON, Form Data).",
    )
    body_content = FormulaField(
        blank=True,
        help_text="The content of the body of the HTTP request.",
    )
    timeout = models.PositiveIntegerField(
        default=30,
        validators=[
            MinValueValidator(1, message="Value cannot be less than 1."),
            MaxValueValidator(120, message="Value cannot be greater than 120."),
        ],
        help_text="The timeout for the HTTP request in seconds.",
    )


class CoreHTTPDataSourceService(CoreHTTPRequestService):
    """
    An HTTP request used as a data source. It always sends a GET without a
    body, so it only uses the URL, the headers, the query params and the
    timeout of its parent. It returns either the response as one record, or the
    list of records found in the response at `list_path`.
    """

    returns_list = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether the records are a list in the response, at "
        "`list_path`, instead of the response being one record.",
    )
    list_path = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_default="",
        help_text="The dotted path to the list in the response. Blank means the "
        "response itself is the list.",
    )


class HTTPFormData(models.Model):
    """
    Model to store Form data.
    """

    service = models.ForeignKey(
        CoreHTTPRequestService, on_delete=models.CASCADE, related_name="form_data"
    )
    key = models.CharField(max_length=255, help_text="The form data key.")
    value = FormulaField(blank=True, help_text="The form data value.")

    class Meta:
        # The order they were added in, so the request and its export read the
        # same each time.
        ordering = ("id",)


class HTTPHeader(models.Model):
    """
    Model to store HTTP headers.
    """

    service = models.ForeignKey(
        CoreHTTPRequestService, on_delete=models.CASCADE, related_name="headers"
    )
    key = models.CharField(max_length=255, help_text="The header key.")
    value = FormulaField(blank=True, help_text="The header value.")

    class Meta:
        # The order they were added in, so the request and its export read the
        # same each time.
        ordering = ("id",)


class HTTPQueryParam(models.Model):
    """
    Model to store HTTP query parameters.
    """

    service = models.ForeignKey(
        CoreHTTPRequestService, on_delete=models.CASCADE, related_name="query_params"
    )
    key = models.CharField(max_length=255, help_text="The query parameter key.")
    value = FormulaField(blank=True, help_text="The query parameter value.")

    class Meta:
        # The order they were added in, so the request and its export read the
        # same each time.
        ordering = ("id",)


class CoreSMTPEmailService(Service):
    """
    A service for sending emails via SMTP.
    """

    use_instance_smtp_settings = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether to use the instance-level Django SMTP configuration.",
    )
    from_email = FormulaField(
        help_text="The sender's email address.",
    )
    from_name = FormulaField(
        blank=True,
        help_text="The sender's name.",
    )
    to_emails = FormulaField(
        help_text="Comma-separated list of recipient email addresses.",
    )
    cc_emails = FormulaField(
        blank=True,
        help_text="Comma-separated list of CC email addresses.",
    )
    bcc_emails = FormulaField(
        blank=True,
        help_text="Comma-separated list of BCC email addresses.",
    )
    subject = FormulaField(
        help_text="The email subject.",
    )
    body_type = models.CharField(
        max_length=10,
        choices=[
            ("plain", "Plain Text"),
            ("html", "HTML"),
        ],
        default="plain",
        help_text="The type of the email body (plain text or HTML).",
    )
    body = FormulaField(
        help_text="The email body content.",
    )

    @property
    def instance_smtp_settings_enabled(self) -> bool:
        return self.get_type().instance_smtp_is_available()


class CoreRouterService(Service):
    default_edge_label = models.CharField(
        blank=True,
        max_length=75,
        help_text="The label to apply next to router edge.",
    )


class CoreRouterServiceEdge(models.Model):
    uid = models.UUIDField(default=uuid.uuid4)
    label = models.CharField(
        blank=True,
        max_length=75,
        help_text="The label to apply next to router edge.",
    )
    order = models.DecimalField(
        help_text="Lowest first.",
        max_digits=40,
        decimal_places=20,
        editable=False,
        default=1,
    )
    condition = FormulaField(
        help_text="The formula that must evaluate to true for this edge to be followed.",
    )
    service = models.ForeignKey(
        CoreRouterService, on_delete=models.CASCADE, related_name="edges"
    )

    class Meta:
        ordering = ("order",)


class CoreGotoService(Service):
    """
    A service that, when its condition formula evaluates to true, redirects
    execution to the configured destination instead of the natural next step.

    This makes while loops, retries, and conditional jumps possible.
    """

    condition = FormulaField(
        help_text="The formula that must evaluate to true for the jump to the "
        "destination service to be followed.",
    )
    destination_service = models.ForeignKey(
        Service,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The service to jump to when the condition evaluates to true.",
    )


class CoreWaitService(Service):
    """
    A service that pauses, either for a number of seconds (`duration` mode) or
    until a date and time (`until` mode). The pause is not spent here: the
    service asks the consumer that dispatched it to resume it later (see
    `PendingDispatch`), so no worker is held while waiting.

    Both formulas stay stored when the mode changes, only the active mode's one
    is resolved.
    """

    seconds = FormulaField(
        default="",
        blank=True,
        help_text="A formula resolving to the number of seconds to wait before "
        "continuing.",
    )
    mode = models.CharField(
        max_length=10,
        choices=WAIT_MODE.choices,
        default=WAIT_MODE.DURATION,
        db_default=WAIT_MODE.DURATION,
        help_text="Whether to wait for the number of seconds in `seconds` "
        "(`duration`) or until the date and time in `until` (`until`).",
    )
    until = FormulaField(
        default="",
        blank=True,
        help_text="A formula resolving to the date and time to wait until before "
        "continuing.",
    )
    timezone = models.CharField(
        max_length=255,
        default=WAIT_TIMEZONE_DEFAULT,
        db_default=WAIT_TIMEZONE_DEFAULT,
        help_text="The IANA timezone that a date and time without an offset of its "
        "own is read in.",
    )


class CorePeriodicService(Service):
    last_periodic_run = models.DateTimeField(
        null=True,
        help_text="Timestamp when the service was last executed periodically. This "
        "value is used to calculate when it should be run.",
    )
    next_run_at = models.DateTimeField(
        null=True,
        db_index=True,
        db_default=None,
        help_text="The next scheduled time for this service to run. Automatically "
        "calculated based on the interval and schedule fields.",
    )
    interval = models.CharField(
        max_length=10,
        choices=PERIODIC_INTERVAL_CHOICES,
        null=True,
        default=None,
        help_text="The interval frequency for running the service.",
    )
    timezone = models.CharField(
        max_length=255,
        default=PERIODIC_TIMEZONE_DEFAULT,
        db_default=PERIODIC_TIMEZONE_DEFAULT,
        help_text="The IANA timezone that the hour, minute, day of week and day of "
        "month are expressed in. The schedule keeps this local time across daylight "
        "saving transitions.",
    )
    minute = models.PositiveSmallIntegerField(
        default=0,
        help_text="The minute of the hour when to run (0-59). Required for hourly, "
        "daily, weekly, monthly intervals.",
    )
    hour = models.PositiveSmallIntegerField(
        default=0,
        help_text="The hour of the day when to run (0-23). Required for daily, "
        "weekly, monthly intervals.",
    )
    day_of_week = models.PositiveSmallIntegerField(
        default=0,
        help_text="The day of the week when to run (0=Monday, 6=Sunday). Required "
        "for weekly intervals.",
    )
    day_of_month = models.PositiveSmallIntegerField(
        default=1,
        help_text="The day of the month when to run (1-31). Required for monthly "
        "intervals.",
    )


class CoreHTTPTriggerService(Service):
    """
    A service for handling HTTP webhook requests.
    """

    uid = models.UUIDField(
        default=uuid.uuid4,
        help_text="The service identifier for the webhook.",
    )

    exclude_get = models.BooleanField(
        default=False,
        help_text="Whether the service should exclude GET requests for added security. "
        "By default all HTTP methods listed in the API endpoint are supported.",
    )

    is_public = models.BooleanField(
        default=False,
        help_text="Defines whether the service is published or not.",
    )

    wait_for_response = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Whether the caller should wait for the workflow response.",
    )
    response_timeout_seconds = models.PositiveSmallIntegerField(
        default=10,
        db_default=10,
        validators=[
            MinValueValidator(1, message="Value cannot be less than 1."),
            MaxValueValidator(
                settings.AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS,
                message="Value exceeds the maximum workflow response timeout.",
            ),
        ],
        help_text="The maximum time to wait for the workflow response in seconds.",
    )

    class Meta:
        indexes = [
            # Every incoming webhook request looks its trigger up by uid.
            models.Index(fields=["uid"], name="integ_http_trigger_uid_idx"),
        ]


class CoreInboundEmailTriggerService(Service):
    """
    A trigger service that starts a workflow when an email is delivered to its
    generated inbound email address.
    """

    token = models.CharField(
        max_length=32,
        default=generate_inbound_email_token,
        db_index=True,
        help_text="The localpart of the generated inbound email address.",
    )

    is_public = models.BooleanField(
        default=False,
        help_text="Defines whether the service is published or not.",
    )

    @property
    def email_address(self) -> str | None:
        """
        The full inbound email address for this trigger, or None when the
        instance has no inbound email domain configured.
        """

        if not settings.INBOUND_EMAIL_DOMAIN:
            return None

        return f"{self.token}@{settings.INBOUND_EMAIL_DOMAIN}"

    @property
    def test_email_address(self) -> str | None:
        """
        The `test-` prefixed address that targets the draft version of the
        workflow (a test run) instead of the published one, or None when the
        instance has no inbound email domain configured.
        """

        from baserow.contrib.integrations.core.inbound_email import (
            INBOUND_EMAIL_TEST_PREFIX,
        )

        if not settings.INBOUND_EMAIL_DOMAIN:
            return None

        return (
            f"{INBOUND_EMAIL_TEST_PREFIX}{self.token}@{settings.INBOUND_EMAIL_DOMAIN}"
        )

    @property
    def max_message_size_mb(self) -> int:
        """
        The largest email, in MB, the instance's inbound mail server accepts.
        Mirrors the receiver's configuration so the limit can be shown next to
        the address.
        """

        return settings.INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB
