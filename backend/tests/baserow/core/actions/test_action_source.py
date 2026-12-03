from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser

import pytest

from baserow.api.sessions import set_untrusted_client_session_id
from baserow.contrib.database.rows.actions import CreateRowsActionType
from baserow.core.action.context import (
    get_action_source,
    set_action_source,
    without_undo_redo_registration,
)
from baserow.core.action.signals import action_done


@pytest.mark.django_db
def test_the_source_follows_the_client_session_unless_one_is_set(data_fixture):
    user = data_fixture.create_user(session_id=None)
    assert get_action_source(user) == "api"

    set_untrusted_client_session_id(user, "session-1")
    assert get_action_source(user) == "browser"

    set_action_source(user, "assistant")
    assert get_action_source(user) == "assistant"


def test_an_anonymous_visitor_acts_from_a_public_page():
    assert get_action_source(AnonymousUser()) == "public"


@pytest.mark.django_db
def test_clearing_the_undo_session_keeps_the_source(data_fixture):
    user = data_fixture.create_user()
    set_untrusted_client_session_id(user, "session-1")

    with without_undo_redo_registration(user):
        assert get_action_source(user) == "browser"

    set_untrusted_client_session_id(user, None)
    assert get_action_source(user) == "api"


@pytest.mark.django_db
def test_a_done_action_carries_its_source(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    set_untrusted_client_session_id(user, "session-1")

    with patch.object(action_done, "send") as send:
        CreateRowsActionType.do(user=user, table=table, rows_values=[{}])

    assert send.call_args.kwargs["action_source"] == "browser"
