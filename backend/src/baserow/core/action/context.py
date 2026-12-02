from contextlib import contextmanager
from typing import Iterator

from django.contrib.auth.models import AbstractUser

from baserow.api.sessions import (
    get_client_undo_redo_action_group_id,
    get_untrusted_client_session_id,
    set_client_undo_redo_action_group_id,
    set_untrusted_client_session_id,
)

ACTION_SOURCE_USER_ATTR = "action_source"
BROWSER_ACTION_SOURCE = "browser"
API_ACTION_SOURCE = "api"
PUBLIC_ACTION_SOURCE = "public"
SCHEDULED_ACTION_SOURCE = "scheduled"


def set_action_source(user: AbstractUser | None, source: str | None) -> None:
    """
    Names the channel the user's next actions come from, like an AI assistant,
    for what listens to `action_done`, such as analytics.

    :param user: The user doing the actions. Without one, the actions are public
        and nothing is set.
    :param source: The channel, or None to tell it from the client session again.
    """

    if user is not None:
        setattr(user, ACTION_SOURCE_USER_ATTR, source)


def get_action_source(user: AbstractUser | None) -> str:
    """
    :param user: The user doing the actions.
    :return: The channel set for the user, else a public page for no user or an
        anonymous visitor, else the browser when the request named a client
        session, else the API.
    """

    source = getattr(user, ACTION_SOURCE_USER_ATTR, None)
    if source is not None:
        return source
    if user is None or user.is_anonymous:
        return PUBLIC_ACTION_SOURCE
    if get_untrusted_client_session_id(user) is not None:
        return BROWSER_ACTION_SOURCE
    return API_ACTION_SOURCE


@contextmanager
def undo_redo_session(
    user: AbstractUser, session_id: str | None, action_group_id: str | None
) -> Iterator[None]:
    """
    Runs undoable actions in the given undo session and action group, like a
    request with those headers, and puts back the previous ones afterwards. The
    actions keep the source they had before the session changed.

    :param user: The user doing the actions.
    :param session_id: The session that `ActionHandler.undo`/`redo` select on.
    :param action_group_id: The group of actions that are undone together.
    """

    previous_session_id = get_untrusted_client_session_id(user)
    previous_action_group_id = get_client_undo_redo_action_group_id(user)
    previous_source = getattr(user, ACTION_SOURCE_USER_ATTR, None)
    set_action_source(user, get_action_source(user))
    set_untrusted_client_session_id(user, session_id)
    set_client_undo_redo_action_group_id(user, action_group_id)
    try:
        yield
    finally:
        set_untrusted_client_session_id(user, previous_session_id)
        set_client_undo_redo_action_group_id(user, previous_action_group_id)
        set_action_source(user, previous_source)


@contextmanager
def without_undo_redo_registration(user: AbstractUser) -> Iterator[None]:
    """
    Runs undoable actions without them entering the user's undo stack.

    Actions are still registered and still send `action_done`, so row history,
    the audit log, webhooks and realtime updates behave normally. Only the
    session id is cleared, and `ActionHandler.undo`/`redo` select on it, so
    these actions can never be picked up.

    :param user: The user whose session id should be suppressed for the block.
    """

    with undo_redo_session(user, None, None):
        yield
