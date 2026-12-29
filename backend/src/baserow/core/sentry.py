import logging
import re
from contextlib import contextmanager
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from loguru import logger

SENTRY_LOG_PREFIX = "[SENTRY]"


def _get_sentry_event_message(event: dict[str, Any]) -> str:
    exception_values = event.get("exception", {}).get("values", [])
    if exception_values:
        exception = exception_values[-1]
        exception_type = exception.get("type", "UnknownError")
        exception_value = exception.get("value", "")
        if exception_value:
            return f"{exception_type}: {exception_value}"
        return exception_type

    log_entry = event.get("logentry", {})
    if log_entry.get("formatted"):
        return log_entry["formatted"]
    if log_entry.get("message"):
        return log_entry["message"]
    if event.get("message"):
        return str(event["message"])

    return "Sentry event captured without a message."


def log_sentry_event_to_console(event: dict[str, Any]) -> None:
    level = str(event.get("level", "error")).upper()
    event_id = event.get("event_id", "unknown")
    message = _get_sentry_event_message(event)
    logger.error(f"{SENTRY_LOG_PREFIX} [{level}] [{event_id}] {message}")


# asyncio logs a benign websocket close as "<ExceptionType> exception in shielded
# future". A clean ConnectionClosedOK is always noise; a ConnectionClosedError is
# only noise for a keepalive timeout. Their rate lives in the
# baserow.websocket_disconnects metric. Anchoring on the exception type keeps real
# errors reportable, including abnormal 1006 closes (which also flag mass
# disconnects from worker restarts) and protocol errors.
_OK_CLOSE_LOG = "ConnectionClosedOK exception in shielded future"
_ERR_CLOSE_LOG = "ConnectionClosedError exception in shielded future"
# Logged since Python 3.14 when a timed-out health probe cancels its request.
_CANCELLED_REQUEST_LOG = "CancelledError exception in shielded future"


def _is_health_check_event(event: dict[str, Any]) -> bool:
    url = (event.get("request") or {}).get("url") or ""
    return urlparse(url).path == reverse("api:health:public_health_check")


def drop_expected_asyncio_disconnect_events(
    event: dict[str, Any], hint: dict[str, Any]
) -> dict[str, Any] | None:
    """Sentry before_send hook that drops expected client-disconnect noise."""

    log_record = hint.get("log_record")
    if not isinstance(log_record, logging.LogRecord):
        return event

    if log_record.name != "asyncio":
        return event

    # This relies on asyncio's exact log format: getMessage() does %-style arg
    # interpolation on the raw record, and the prefixes above match what the
    # current Python/websockets stack emits. The asyncio name guard bounds the
    # blast radius, but if asyncio ever reuses this log path for a different
    # exception sharing the prefix, the suppression would silently expand. The
    # baserow.websocket_disconnects metric is the format-independent source of
    # truth if that ever happens.
    message = log_record.getMessage()
    if message.startswith(_OK_CLOSE_LOG):
        return None
    if message.startswith(_ERR_CLOSE_LOG) and "keepalive ping timeout" in message:
        return None
    if message.startswith(_CANCELLED_REQUEST_LOG) and _is_health_check_event(event):
        return None

    return event


def drop_abandoned_span_context_detach_events(
    event: dict[str, Any], hint: dict[str, Any]
) -> dict[str, Any] | None:
    """
    Sentry before_send hook that drops OpenTelemetry's "Failed to detach context"
    error when the token was created in another Context. It matches that symptom,
    not its cause, so it also drops it for an attach/detach pair of our own split
    across Contexts, e.g. by `sync_to_async`; the log line still shows it. Known
    cause: a span left open by a client disconnect and garbage collected during a
    later request.
    """

    log_record = hint.get("log_record")
    if (
        isinstance(log_record, logging.LogRecord)
        and log_record.name == "opentelemetry.context"
        and log_record.getMessage() == "Failed to detach context"
        and log_record.exc_info is not None
        and isinstance(log_record.exc_info[1], ValueError)
        and str(log_record.exc_info[1]).endswith("was created in a different Context")
    ):
        return None

    return event


_TOKEN_IN_URL_RE = re.compile(
    r"(private-link(?:/|%(?:25)*2F))(?:[0-9a-f]|%(?:25)*[0-9a-f]{2}){64}",
    re.IGNORECASE | re.ASCII,
)


def _redact_private_link_tokens(value: Any) -> Any:
    if isinstance(value, str):
        return _TOKEN_IN_URL_RE.sub(r"\1[Filtered]", value)
    if isinstance(value, dict):
        return {key: _redact_private_link_tokens(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_private_link_tokens(item) for item in value]
    return value


def redact_private_link_tokens(
    event: dict[str, Any], hint: dict[str, Any]
) -> dict[str, Any]:
    """
    Sentry hook that replaces the token of every private link URL in the event or
    transaction, like in the Referer header, the request URL or a breadcrumb, with
    `[Filtered]`.
    """

    return _redact_private_link_tokens(event)


_MODULES_WITH_DECRYPTED_SECRETS = (
    "baserow.core.encryption",
    "baserow.core.stored_secrets",
    "baserow.contrib.database.webhooks",
)


def drop_locals_with_decrypted_secrets(
    event: dict[str, Any], hint: dict[str, Any]
) -> dict[str, Any]:
    """
    Sentry before_send hook that removes the local variables of every frame when the
    error passed through code that holds decrypted secrets. The code it calls, like
    the ORM or an HTTP client, gets those secrets too, under names the scrubber of
    Sentry doesn't know.

    :param event: The event, as Sentry would send it.
    :param hint: Not used.
    :return: The event, without the local variables if they could hold a secret.
    """

    frames = [
        frame
        for exception in (event.get("exception") or {}).get("values") or []
        for frame in (exception.get("stacktrace") or {}).get("frames") or []
    ]
    if any(
        (frame.get("module") or "").startswith(_MODULES_WITH_DECRYPTED_SECRETS)
        for frame in frames
    ):
        for frame in frames:
            frame.pop("vars", None)
    return event


def before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """
    Sentry before_send hook: drops the expected client-disconnect noise, see
    `drop_expected_asyncio_disconnect_events` and
    `drop_abandoned_span_context_detach_events`. Removes what must stay secret from
    the other events, see `drop_locals_with_decrypted_secrets` and
    `redact_private_link_tokens`.
    """

    event = drop_expected_asyncio_disconnect_events(event, hint)
    if event is None:
        return None
    event = drop_abandoned_span_context_detach_events(event, hint)
    if event is None:
        return None
    event = drop_locals_with_decrypted_secrets(event, hint)
    return redact_private_link_tokens(event, hint)


def setup_user_in_sentry(user):
    """
    This function sets the user in the Sentry context. This is useful for debugging
    and error tracking, and ensure no sensitive information is sent to Sentry.

    :param user: The user that needs to be set in the Sentry context.
    """

    if not settings.SENTRY_DSN:
        return

    from sentry_sdk import set_user

    set_user({"id": user.id})


def patch_user_model_str():
    """
    This function patches the user model to return the user id instead of the email, to
    ensure no sensitive user information is sent to Sentry.
    """

    User = get_user_model()
    User.__str__ = lambda self: str(self.id)


@contextmanager
def ignore_sentry_exceptions(
    exception_types: tuple[type[BaseException], ...]
    | Callable[[], tuple[type[BaseException], ...]],
) -> Iterator[None]:
    """
    Drops the Sentry events of the given exception types that are captured inside
    the block. Other exceptions, messages and transactions are still sent. Use it
    around code that reports these errors back to the user, like a connection test
    of an AI provider, because the AI client integrations of Sentry capture every
    client error before the calling code can handle it.

    :param exception_types: The exceptions, including their subclasses, to drop.
        Can be a function returning them, which is only called when Sentry is
        enabled, so the modules they come from aren't imported otherwise.
    """

    if not settings.SENTRY_DSN:
        yield
        return

    if callable(exception_types):
        exception_types = exception_types()

    with _drop_sentry_exceptions(lambda exc: isinstance(exc, exception_types)):
        yield


@contextmanager
def ignore_sentry_exceptions_if(
    should_ignore: Callable[[BaseException], bool],
) -> Iterator[None]:
    """
    Like `ignore_sentry_exceptions`, but drops the Sentry events of the exceptions
    for which `should_ignore` returns True.

    :param should_ignore: Called with each captured exception, only when Sentry is
        enabled.
    """

    if not settings.SENTRY_DSN:
        yield
        return

    with _drop_sentry_exceptions(should_ignore):
        yield


@contextmanager
def _drop_sentry_exceptions(
    should_drop: Callable[[BaseException], bool],
) -> Iterator[None]:
    import sentry_sdk

    def drop_ignored_exceptions(
        event: dict[str, Any], hint: dict[str, Any]
    ) -> dict[str, Any] | None:
        exc_info = hint.get("exc_info")
        if exc_info and should_drop(exc_info[1]):
            return None
        if exc_info:
            _mark_sent_to_sentry(exc_info[1])
        return event

    with sentry_sdk.new_scope() as scope:
        scope.add_event_processor(drop_ignored_exceptions)
        yield


_SENT_TO_SENTRY_ATTRIBUTE = "_baserow_sent_to_sentry"


def _mark_sent_to_sentry(exc: BaseException) -> None:
    try:
        setattr(exc, _SENT_TO_SENTRY_ATTRIBUTE, True)
    except AttributeError:
        pass


def was_sent_to_sentry(exc: BaseException) -> bool:
    """
    Whether the exception, or one of its causes, was captured inside an
    `ignore_sentry_exceptions` or `ignore_sentry_exceptions_if` block and kept, like
    a provider error the AI client integrations of Sentry captured. Use it to avoid
    sending the same error again.

    :param exc: The exception to check.
    """

    seen = set()
    while exc is not None and id(exc) not in seen:
        if getattr(exc, _SENT_TO_SENTRY_ATTRIBUTE, False):
            return True
        seen.add(id(exc))
        exc = exc.__cause__
    return False
