from enum import StrEnum

from baserow.core.exceptions import UntrustedContentCannotBePublished
from baserow.core.integrations.exceptions import IntegrationImproperlyConfigured
from baserow.core.telemetry.dispatch import DispatchOutcome, common_outcome_for


class PublishOutcome(StrEnum):
    """What became of a publish. Holds every `DispatchOutcome` value."""

    COMPLETED = DispatchOutcome.COMPLETED.value
    FAILED = DispatchOutcome.FAILED.value
    THROTTLED = DispatchOutcome.THROTTLED.value
    DENIED = DispatchOutcome.DENIED.value
    ERROR = DispatchOutcome.ERROR.value
    # The builder holds imported content nobody trusted yet.
    UNTRUSTED_CONTENT = "untrusted_content"
    # One of its integrations can't be exported as it is.
    INTEGRATION_IMPROPERLY_CONFIGURED = "integration_improperly_configured"


def publish_outcome_for(exc: Exception) -> PublishOutcome:
    """
    :param exc: What a publish raised.
    :return: What became of the publish.
    """

    if isinstance(exc, UntrustedContentCannotBePublished):
        return PublishOutcome.UNTRUSTED_CONTENT
    if isinstance(exc, IntegrationImproperlyConfigured):
        return PublishOutcome.INTEGRATION_IMPROPERLY_CONFIGURED
    return PublishOutcome(common_outcome_for(exc))
