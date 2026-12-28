import json
from copy import deepcopy
from typing import Any, Optional
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.dispatch import receiver

from loguru import logger

from baserow.core.action.signals import ActionCommandType, action_done
from baserow.core.models import Application, Workspace
from baserow.core.registries import subject_type_registry
from baserow.core.utils import exception_capturer

_posthog = None

# The longest text an oversized event may hold, tried in order until it fits.
_TEXT_LIMITS = (32_768, 8_192, 2_048, 512, 128)


def _shorten_texts(value: Any, max_chars: int) -> Any:
    """
    Copy a JSON value with every longer text in it cut.

    :param value: The value, as cleaned by the Posthog client.
    :param max_chars: How many characters to keep of each text.
    :return: The shortened copy.
    """

    if isinstance(value, str) and len(value) > max_chars:
        return f"{value[:max_chars]}... [{len(value) - max_chars} characters cut]"
    if isinstance(value, dict):
        return {key: _shorten_texts(item, max_chars) for key, item in value.items()}
    if isinstance(value, list):
        return [_shorten_texts(item, max_chars) for item in value]
    return value


def fit_event_to_size_limit(event: dict[str, Any]) -> dict[str, Any]:
    """
    Shrink an event that is larger than the Posthog client accepts.

    The client drops such an event without marking it as done in its queue, so
    every later `flush()` in the process would wait for it forever. Long texts are
    cut first. If that isn't enough, the largest properties are left out.

    :param event: The complete event, right before the client queues it.
    :return: The event itself if it fits, otherwise a smaller copy that has the
        `event_truncated` property.
    """

    from posthog.consumer import MAX_MSG_SIZE
    from posthog.request import DatetimeSerializer

    def get_size(value: Any) -> int:
        # Must match how the client's consumer measures an event.
        return len(json.dumps(value, cls=DatetimeSerializer).encode())

    if get_size(event) <= MAX_MSG_SIZE:
        return event

    original = {**event["properties"], "event_truncated": True}
    for max_chars in _TEXT_LIMITS:
        properties = _shorten_texts(original, max_chars)
        fitted = {**event, "properties": properties}
        if get_size(fitted) <= MAX_MSG_SIZE:
            return fitted

    for key in sorted(properties, key=lambda k: get_size(properties[k]), reverse=True):
        del properties[key]
        if get_size(fitted) <= MAX_MSG_SIZE:
            break
    return fitted


def get_posthog_client():
    """
    Returns the Posthog instance configured according to the settings. If Posthog is
    disabled, the instance will have the `disabled` attribute set to True.
    """

    from posthog import Posthog

    global _posthog
    if _posthog is None:
        _posthog = Posthog(
            settings.POSTHOG_PROJECT_API_KEY,
            host=settings.POSTHOG_HOST,
            disabled=not settings.POSTHOG_ENABLED,
            # Events are sent from our servers, so a location would be theirs,
            # never the user's. Already the client's default, stated so that a
            # new default can't turn it on.
            disable_geoip=True,
            before_send=fit_event_to_size_limit,
        )
    return _posthog


def capture_event(distinct_id: str, event: str, properties: dict):
    """
    Capture a single Posthog event.

    :param distinct_id: The distinct ID of the event.
    :param event: The event type name.
    :param properties: A dictionary containing all properties that must be added to
        the event.
    """

    posthog_client = get_posthog_client()
    if posthog_client.disabled:
        return

    try:
        posthog_client.capture(
            distinct_id=distinct_id,
            event=event,
            properties=properties,
        )
    except Exception as e:
        logger.warning(
            "Failed to log to Posthog because of {e}.",
            e=str(e),
        )
        exception_capturer(e)


def capture_event_without_person(
    distinct_id: str, event: str, properties: dict
) -> None:
    """
    Capture an event no person did, like a trigger's run, without creating a person
    profile for its distinct ID.

    :param distinct_id: What the event is about, like `agent_1`.
    :param event: The event type name.
    :param properties: The properties of the event.
    """

    capture_event(distinct_id, event, {**properties, "$process_person_profile": False})


def capture_user_event(
    user: AbstractUser,
    event: str,
    properties: dict,
    session: Optional[str] = None,
    workspace: Optional[Workspace] = None,
):
    """
    Captures a Posthog event of a user in a consistent property format.

    :param user: The user that performed the event.
    :param event: Unique name identifying the event.
    :param properties: A dictionary containing the properties that must be added.
        Note that the `user_email`, `user_session`, `workspace_id`,
        and `workspace_name` will be overwritten.
    :param session: A unique session id that identifies the user throughout their
        session.
    :param workspace: Optionally the workspace related to the event.
    """

    has_person_profile = True
    if user is None or user.is_anonymous:
        # The user_id cannot be None. It's needed by Posthog to identify the user
        user_id = str(uuid4())
        user_email = None
    else:
        user_id = user.id
        has_person_profile = subject_type_registry.get_specific_type(
            user
        ).is_interactive_user
        # The email of a subject that isn't a person, like an identity, is a key.
        user_email = user.email if has_person_profile else None

    properties["user_email"] = user_email

    if session is not None:
        properties["user_session"] = session

    if workspace is not None:
        properties["workspace_id"] = workspace.id

    if has_person_profile:
        capture_event(user_id, event, properties)
    else:
        capture_event_without_person(user_id, event, properties)


def capture_application_event(
    application: Application,
    user: Optional[AbstractUser],
    event: str,
    properties: dict,
    distinct_id: Optional[str] = None,
) -> None:
    """
    Capture an event about an application: as the member who caused it, or without
    a person when no member did, such as a published-site visitor, an automation run
    or a trigger.

    The properties hold ids, types, counts, booleans, outcomes and durations only.
    Never names, titles, slugs, URLs, formulas, row or form data, what an action or
    a request returned, or anything about a published-site visitor or app user (id,
    email, IP address, user agent, referrer, page URL or session).

    :param application: The application. A published copy, which has no
        workspace, is replaced by the application it was published from, so its
        events carry the same id and workspace as the editor's.
    :param user: The member who caused the event. None, an anonymous user and a
        published-site app user are never captured as a person.
    :param event: The event type name.
    :param properties: The event's own properties. `application_id`,
        `application_type` and `workspace_id` are added.
    :param distinct_id: Who the event is about when no member caused it. Defaults
        to `{application_type}_{application_id}`, like `builder_1`.
    """

    type_ = application.get_type()
    if application.workspace_id is None:
        application = type_.get_draft_application(application)
    application_type = type_.type
    properties = {
        **properties,
        "application_id": application.id,
        "application_type": application_type,
        "workspace_id": application.workspace_id,
    }
    # A published-site app user (`UserSourceUser`) and an anonymous user aren't
    # `AbstractUser`s, so neither ever gets a person.
    if isinstance(user, AbstractUser) and user.is_authenticated:
        capture_user_event(user, event, properties)
    else:
        capture_event_without_person(
            distinct_id or f"{application_type}_{application.id}", event, properties
        )


@receiver(action_done)
def capture_event_action_done(
    sender,
    user,
    action_type,
    action_params,
    action_timestamp,
    action_command_type,
    workspace,
    session,
    action_source,
    **kwargs,
):
    if not settings.POSTHOG_ENABLED:
        return

    # Only capture do commands for now because the undo might make it more difficult
    # to do analytics on the data.
    if (
        action_command_type == ActionCommandType.DO
        and action_type.capture_analytics_event
    ):
        properties = action_type.get_analytics_properties(deepcopy(action_params))
        properties["action_source"] = action_source
        transaction.on_commit(
            lambda: capture_user_event(
                user, action_type.type, properties, workspace=workspace, session=session
            ),
            robust=True,
        )
