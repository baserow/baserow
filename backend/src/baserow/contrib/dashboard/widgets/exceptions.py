from rest_framework.exceptions import ValidationError


class WidgetDoesNotExist(Exception):
    """Raised when a widget does not exist."""


class WidgetTypeDoesNotExist(Exception):
    """Raised when a widget type does not exist."""


class WidgetImproperlyConfigured(Exception):
    """Raised when the widget settings is not allowed."""


class WidgetLayoutInvalid(Exception):
    """Raised when a dashboard widget layout is malformed or invalid."""


class InvalidDashboardFilterValue(ValidationError):
    """The viewer's selection is incompatible with the current filter format."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)
