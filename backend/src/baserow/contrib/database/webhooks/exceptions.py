class TableWebhookDoesNotExist(Exception):
    """Raised when trying to fetch a webhook that does not exist."""


class TableWebhookMaxAllowedCountExceeded(Exception):
    """Raised when trying to create more webhooks than a table allows."""


class TableWebhookEventConfigFieldNotInTable(Exception):
    """Raised when trying to update the"""

    def __init__(self, field_id=None, *args, **kwargs):
        self.field_id = field_id
        super().__init__(
            f"The field {field_id} does not belong to the table.",
            *args,
            **kwargs,
        )


class TableWebhookEventConfigViewNotInTable(Exception):
    """Raised when trying to update the"""

    def __init__(self, view_id=None, *args, **kwargs):
        self.view_id = view_id
        super().__init__(
            f"The view {view_id} does not belong to the table.",
            *args,
            **kwargs,
        )


class TableWebhookHeaderUnreadable(Exception):
    """Raised when the value of a header can't be decrypted, so it can't be sent."""

    def __init__(self, name: str, *args, **kwargs):
        self.name = name
        super().__init__(
            f"The call wasn't made because the value of the header {name} can't be "
            "decrypted. Enter it again in the webhook settings.",
            *args,
            **kwargs,
        )


class SkipWebhookCall(Exception):
    """Raised when the webhook call must be skipped"""


class WebhookPayloadTooLarge(Exception):
    """Raised when the webhook payload is too large and exceeds the batches limit."""
