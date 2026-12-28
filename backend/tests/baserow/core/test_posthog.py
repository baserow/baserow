from threading import Thread
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.test.utils import override_settings

import pytest

from baserow.core.action.registries import ActionType
from baserow.core.action.signals import ActionCommandType
from baserow.core.posthog import (
    capture_application_event,
    capture_event_action_done,
    capture_event_without_person,
    capture_user_event,
    get_posthog_client,
)
from baserow.core.user_sources.user_source_user import UserSourceUser
from baserow.test_utils.posthog import collect_posthog_events


@pytest.fixture(autouse=True)
def reset_posthog_instance():
    from baserow.core import posthog

    posthog._posthog = None
    yield
    posthog._posthog = None


class TestActionType(ActionType):
    type = "test"
    analytics_params = ["must_be_kept"]

    class Params:
        must_be_kept: str
        must_be_removed: str

    def do(cls, *args, **kwargs):
        pass

    def scope(cls, *args, **kwargs):
        pass


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=False)
def test_not_capture_event_if_not_enabled(data_fixture):
    posthog = get_posthog_client()

    assert posthog.disabled is True
    posthog.capture = MagicMock()

    user = data_fixture.create_user()
    capture_user_event(user, "test", {})
    posthog.capture.assert_not_called()


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
def test_capture_event_if_enabled(data_fixture):
    posthog = get_posthog_client()

    assert posthog.disabled is False
    posthog.capture = MagicMock()

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace()
    capture_user_event(user, "test", {}, session="session", workspace=workspace)
    posthog.capture.assert_called_once_with(
        distinct_id=user.id,
        event="test",
        properties={
            "user_email": user.email,
            "user_session": "session",
            "workspace_id": workspace.id,
        },
    )


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
@patch("baserow.core.posthog.capture_user_event")
def test_capture_event_action_done(
    mock_capture_event, data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()

    def action_done():
        capture_event_action_done(
            sender=None,
            user=user,
            action_type=TestActionType(),
            action_params={"must_be_kept": "yes", "must_be_removed": "yes"},
            action_timestamp=None,
            action_command_type=ActionCommandType.DO,
            workspace=None,
            session="session",
            action_source="browser",
        )

    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            action_done()
            raise RuntimeError()
    mock_capture_event.assert_not_called()

    with django_capture_on_commit_callbacks(execute=True):
        action_done()
        mock_capture_event.assert_not_called()
    mock_capture_event.assert_called_once_with(
        user,
        "test",
        {"must_be_kept": "yes", "action_source": "browser"},
        workspace=None,
        session="session",
    )


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
@patch("baserow.core.posthog.capture_user_event", side_effect=RuntimeError)
def test_capture_event_action_done_failure_does_not_skip_other_callbacks(
    mock_capture_event, data_fixture, django_capture_on_commit_callbacks
):
    next_callback = MagicMock()

    with django_capture_on_commit_callbacks(execute=True):
        capture_event_action_done(
            sender=None,
            user=data_fixture.create_user(),
            action_type=TestActionType(),
            action_params={"must_be_kept": "yes", "must_be_removed": "yes"},
            action_timestamp=None,
            action_command_type=ActionCommandType.DO,
            workspace=None,
            session="session",
            action_source="browser",
        )
        transaction.on_commit(next_callback)

    mock_capture_event.assert_called_once()
    next_callback.assert_called_once()


class NotCapturedActionType(TestActionType):
    type = "not_captured"
    capture_analytics_event = False


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
@patch("baserow.core.posthog.capture_user_event")
def test_capture_event_action_done_skips_opted_out_types(
    mock_capture_event, data_fixture, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        capture_event_action_done(
            sender=None,
            user=data_fixture.create_user(),
            action_type=NotCapturedActionType(),
            action_params={"must_be_kept": "yes"},
            action_timestamp=None,
            action_command_type=ActionCommandType.DO,
            workspace=None,
            session="session",
            action_source="browser",
        )

    mock_capture_event.assert_not_called()


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
@patch("baserow.core.posthog.capture_user_event")
def test_capture_event_action_done_sends_an_identity_without_a_person_profile(
    mock_capture_event, data_fixture, django_capture_on_commit_callbacks
):
    workspace = data_fixture.create_workspace()
    identity = data_fixture.create_identity(workspace=workspace, name="Writer")

    with django_capture_on_commit_callbacks(execute=True):
        capture_event_action_done(
            sender=None,
            user=identity,
            action_type=TestActionType(),
            action_params={"must_be_kept": "yes"},
            action_timestamp=None,
            action_command_type=ActionCommandType.DO,
            workspace=workspace,
            session=None,
            action_source="agent",
        )

    mock_capture_event.assert_called_once_with(
        identity,
        "test",
        {"must_be_kept": "yes", "action_source": "agent"},
        workspace=workspace,
        session=None,
    )


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
def test_capture_event_without_a_person_profile_leaves_out_the_email(data_fixture):
    posthog = get_posthog_client()
    posthog.capture = MagicMock()
    workspace = data_fixture.create_workspace()
    identity = data_fixture.create_identity(workspace=workspace, name="Writer")

    capture_user_event(identity, "test", {}, workspace=workspace)

    posthog.capture.assert_called_once_with(
        distinct_id=identity.id,
        event="test",
        properties={
            "user_email": None,
            "workspace_id": workspace.id,
            "$process_person_profile": False,
        },
    )


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=False)
@patch("baserow.core.posthog.capture_user_event")
def test_capture_event_action_done_reads_nothing_when_posthog_is_off(
    mock_capture_event, data_fixture
):
    action_type = MagicMock(capture_analytics_event=True)

    capture_event_action_done(
        sender=None,
        user=data_fixture.create_user(),
        action_type=action_type,
        action_params={"must_be_kept": "yes"},
        action_timestamp=None,
        action_command_type=ActionCommandType.DO,
        workspace=None,
        session="session",
        action_source="browser",
    )

    action_type.get_analytics_properties.assert_not_called()
    mock_capture_event.assert_not_called()


def test_capture_event_without_person_skips_the_person_profile():
    with patch("baserow.core.posthog.capture_event") as capture_event:
        capture_event_without_person("agent_1", "test", {"a": 1})

    capture_event.assert_called_once_with(
        "agent_1", "test", {"a": 1, "$process_person_profile": False}
    )


@override_settings(POSTHOG_ENABLED=True)
def test_posthog_client_turns_geoip_off():
    assert get_posthog_client().disable_geoip is True


@pytest.mark.django_db
def test_capture_application_event_captures_a_member_as_a_person(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)

    with collect_posthog_events() as events:
        capture_application_event(builder, user, "test", {"page_id": 1})

    event = events.one("test")
    assert event.distinct_id == user.id
    assert event.has_person
    assert event.properties == {
        "page_id": 1,
        "application_id": builder.id,
        "application_type": "builder",
        "workspace_id": builder.workspace_id,
        "user_email": user.email,
    }


@pytest.mark.django_db
def test_capture_application_event_without_a_member_has_no_person(data_fixture):
    builder = data_fixture.create_builder_application()
    app_user = UserSourceUser(
        user_source=None,
        original_user=None,
        user_id=7,
        username="Visitor",
        email="visitor@example.com",
    )

    with collect_posthog_events() as events:
        for user in (None, AnonymousUser(), app_user):
            capture_application_event(builder, user, "test", {"page_id": 1})

    assert len(events) == 3
    for event in events:
        assert event.distinct_id == f"builder_{builder.id}"
        assert not event.has_person
        # Nothing names the visitor or the app user.
        assert event.properties == {
            "page_id": 1,
            "application_id": builder.id,
            "application_type": "builder",
            "workspace_id": builder.workspace_id,
            "$process_person_profile": False,
        }


@pytest.mark.django_db
def test_capture_application_event_takes_another_distinct_id(data_fixture):
    automation = data_fixture.create_automation_application()

    with collect_posthog_events() as events:
        capture_application_event(
            automation, None, "test", {}, distinct_id="automation_workflow_3"
        )

    event = events.one("test")
    assert event.distinct_id == "automation_workflow_3"
    event.assert_property_keys(
        [
            "application_id",
            "application_type",
            "workspace_id",
            "$process_person_profile",
        ]
    )


@pytest.mark.django_db
def test_posthog_events_fixture_collects_action_events(
    posthog_events, data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()

    with django_capture_on_commit_callbacks(execute=True):
        capture_event_action_done(
            sender=None,
            user=user,
            action_type=TestActionType(),
            action_params={"must_be_kept": "yes", "must_be_removed": "yes"},
            action_timestamp=None,
            action_command_type=ActionCommandType.DO,
            workspace=None,
            session=None,
            action_source="browser",
        )

    posthog_events.one("test").assert_property_keys(
        ["must_be_kept", "action_source", "user_email"]
    )
    with pytest.raises(AssertionError):
        posthog_events.one("test").assert_property_keys(["must_be_kept"])


@pytest.mark.django_db
def test_capture_application_event_attributes_a_published_builder_to_its_draft(
    data_fixture,
):
    builder = data_fixture.create_builder_application()
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=builder, published_to=published)

    with collect_posthog_events() as events:
        capture_application_event(published, None, "test", {})

    event = events.one("test")
    assert event.distinct_id == f"builder_{builder.id}"
    assert event.properties["application_id"] == builder.id
    assert event.properties["workspace_id"] == builder.workspace_id


@pytest.mark.django_db
def test_capture_application_event_attributes_a_published_automation_to_its_draft(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    automation = workflow.automation
    published = data_fixture.create_automation_application(
        workspace=None, published_from=workflow
    )

    with collect_posthog_events() as events:
        capture_application_event(
            published, None, "test", {}, distinct_id="automation_workflow_1"
        )
        capture_application_event(published.application_ptr, None, "test2", {})

    event = events.one("test")
    assert event.distinct_id == "automation_workflow_1"
    assert event.properties["application_id"] == automation.id
    assert event.properties["workspace_id"] == automation.workspace_id
    assert events.one("test2").distinct_id == f"automation_{automation.id}"


@pytest.mark.django_db
def test_capture_application_event_keeps_an_unpublished_copy_without_workspace(
    data_fixture,
):
    orphan = data_fixture.create_builder_application(workspace=None)

    with collect_posthog_events() as events:
        capture_application_event(orphan, None, "test", {})

    assert events.one("test").properties["application_id"] == orphan.id


def _send_and_flush(properties):
    """Send one event through the real client, with only the HTTP request mocked."""

    with patch("posthog.consumer.batch_post") as mock_post:
        client = get_posthog_client()
        client.capture(distinct_id="1", event="test", properties=properties)
        # In a thread, because a dropped event makes `flush` wait forever.
        flush = Thread(target=client.flush, daemon=True)
        flush.start()
        flush.join(timeout=10)
        assert not flush.is_alive(), "flush() is stuck on a dropped event"

    (event,) = mock_post.call_args.kwargs["batch"]
    return event["properties"]


@override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_API_KEY="test")
def test_event_within_the_size_limit_is_sent_unchanged():
    text = "a" * 500_000

    sent = _send_and_flush({"text": text})

    assert sent["text"] == text
    assert "event_truncated" not in sent


@override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_API_KEY="test")
@pytest.mark.parametrize(
    # The limit is on the JSON, where one "é" takes six bytes.
    "text",
    ["a" * 1_000_000, "é" * 200_000],
    ids=["ascii", "non-ascii"],
)
def test_oversized_event_is_sent_with_its_long_texts_cut(text):
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "Hi"}]},
        {"role": "user", "content": [{"type": "tool_result", "content": text}]},
    ]

    sent = _send_and_flush({"$ai_input_tokens": 333188, "$ai_input": messages})

    assert sent["event_truncated"] is True
    assert sent["$ai_input_tokens"] == 333188
    assert sent["$ai_input"][0] == messages[0]
    cut = sent["$ai_input"][1]["content"][0]["content"]
    assert cut == f"{text[:32_768]}... [{len(text) - 32_768} characters cut]"
    # The caller's own data is left alone.
    assert messages[1]["content"][0]["content"] == text


@override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_API_KEY="test")
def test_oversized_event_without_long_texts_loses_its_largest_property():
    sent = _send_and_flush({"ids": list(range(200_000)), "small": [1, 2]})

    assert "ids" not in sent
    assert sent["small"] == [1, 2]
    assert sent["event_truncated"] is True
