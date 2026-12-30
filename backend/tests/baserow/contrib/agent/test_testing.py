from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.auth.models import AbstractUser
from django.test import TestCase
from django.utils import timezone

import pytest
from rest_framework.exceptions import ValidationError

from baserow.contrib.agent.action_tools.action_types import SMTPEmailAgentActionType
from baserow.contrib.agent.actions import TestAgentActionType
from baserow.contrib.agent.channels.exceptions import AgentChannelTypeNotAvailable
from baserow.contrib.agent.channels.visitors import AgentVisitorService
from baserow.contrib.agent.constants import (
    AGENT_TRIGGER_MESSAGE_FAILED,
    ASK_FIRST_INSTRUCTIONS,
    ASK_PERSON_TOOL_NAME,
    DISALLOWED_TOOL_CALL_NOTE,
    REJECTED_TOOL_CALL_NOTE,
    TRIGGER_CONVERSATION_INSTRUCTIONS,
    VISITOR_ASK_FIRST_INSTRUCTIONS,
    VISITOR_CONVERSATION_INSTRUCTIONS,
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_STEP_QUERY_MAX_LENGTH,
)
from baserow.contrib.agent.exceptions import (
    AgentConversationDoesNotExist,
    AgentConversationWaitingForApproval,
    AgentNotReady,
    AgentTestNoAccess,
    AgentTriggerOff,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import AgentConversation, AgentMessage
from baserow.contrib.agent.operations import (
    CreateAgentConversationOperationType,
    CreateAgentMessageOperationType,
    ReadAgentConfigurationOperationType,
    ReadAgentConversationsOperationType,
)
from baserow.contrib.agent.service import AgentService
from baserow.contrib.agent.testing import AgentTestService
from baserow.contrib.agent.tools import testing
from baserow.contrib.agent.triggers.exceptions import AgentTriggerNoAccess
from baserow.contrib.agent.triggers.handler import AgentTriggerHandler
from baserow.contrib.agent.triggers.tasks import hand_off_trigger_queue
from baserow.contrib.agent.types import AgentMessageCreated
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowRowsCreatedTriggerServiceType,
)
from baserow.contrib.integrations.mcp.models import MCPServerTool
from baserow.core.action.registries import action_type_registry
from baserow.core.chat_runs.exceptions import ChatRunLimitReached
from baserow.core.chat_runs.models import ChatRun
from baserow.core.exceptions import PermissionDenied, PermissionException
from baserow.core.handler import CoreHandler
from baserow.core.operations import ApplicationOperationType
from baserow.core.services.exceptions import SampleEventUnavailable
from baserow.core.tools import ToolContext
from baserow.core.trash.handler import TrashHandler
from baserow.core.types import PermissionCheck

from .test_action_tool_runtime import email_call
from .test_ask_person import ask
from .test_replies import (
    add_row,
    agent_with_mcp_tool,
    allow_tools,
    decide,
    reply_state,
    respond,
    row_names,
    tool_call,
)
from .test_web_search import page
from .utils import row_trigger, run_reply


@pytest.fixture
def rows_test(data_fixture, orders) -> SimpleNamespace:
    """A turned off trigger on a table with one row, and a way to test it."""

    orders.table.get_model().objects.create()
    trigger = row_trigger(data_fixture, orders, enabled=False)

    def start(user: AbstractUser = orders.user) -> AgentMessageCreated:
        return AgentTestService().test_trigger(user, orders.agent.id, trigger.id, {})

    return SimpleNamespace(trigger=trigger, start=start, **vars(orders))


def run_of(created: AgentMessageCreated) -> ChatRun:
    return ChatRun.objects.get(id=created.run_id)


def end_reply(created: AgentMessageCreated) -> None:
    AgentMessage.objects.filter(id=created.reply.id).update(status="completed")
    ChatRun.objects.filter(id=created.run_id).delete()


@pytest.fixture(params=["prompt", "channel"])
def new_test(request, channel, member) -> Callable[[str], AgentMessageCreated]:
    """Starts a test of the Agent with a message, as each kind a person writes in."""

    def start(content: str) -> AgentMessageCreated:
        if request.param == "channel":
            return AgentTestService().test_channel(
                member, channel.agent_id, channel.id, content
            )
        return AgentService().create_conversation(
            member, channel.agent_id, uuid4(), uuid4(), content, is_test=True
        )

    return start


def deny(mocker, operation: type[ApplicationOperationType]) -> None:
    check = CoreHandler.check_multiple_permissions

    def checked(
        self, checks: list[PermissionCheck], *args, **kwargs
    ) -> dict[PermissionCheck, bool | PermissionException]:
        if any(check.operation_name == operation.type for check in checks):
            raise PermissionDenied()
        return check(self, checks, *args, **kwargs)

    mocker.patch.object(CoreHandler, "check_multiple_permissions", checked)


@pytest.fixture
def held_test(data_fixture, channel, member, mocker, new_test) -> SimpleNamespace:
    """A test whose reply waits, and someone its owner asked to approve."""

    # The tool doesn't ask outside a test.
    table = allow_tools(data_fixture, channel.agent)
    respond(mocker, ({0: add_row(table)},))
    created = new_test("Add a plan")
    run_reply(run_of(created))
    approver = data_fixture.create_user()
    data_fixture.create_user_workspace(user=approver, workspace=channel.agent.workspace)
    AgentService().request_approval(
        member, channel.agent_id, created.conversation.uuid, [approver.id]
    )
    return SimpleNamespace(
        created=created, table=table, owner=member, approver=approver
    )


@pytest.mark.parametrize(
    "message, title",
    [
        ("Hi", "Test: Hi"),
        ("Test the triage with a lead", "Test the triage with a lead"),
        ("Testimonials summary", "Test: Testimonials summary"),
        ("a" * 300, "Test: " + "a" * 244),
    ],
)
@pytest.mark.django_db
def test_the_title_of_a_test_says_test_once(new_test, message, title):
    assert new_test(message).conversation.title == title


@pytest.mark.django_db
def test_a_simulated_firing_is_a_private_test_of_the_trigger(rows_test, mocker):
    received = respond(mocker)
    before = (rows_test.trigger.enabled, rows_test.trigger.last_fired_on)

    created = rows_test.start()

    conversation = created.conversation
    assert (conversation.is_test, conversation.shared) == (True, False)
    assert conversation.title == "Test: 1"
    assert conversation.owner_user_id == rows_test.user.id
    assert list(conversation.participants.all()) == [rows_test.user]
    assert (conversation.started_by_trigger, conversation.trigger_id) == (
        True,
        rows_test.trigger.id,
    )
    assert (created.message.role, created.message.content) == ("trigger", "1")
    run = run_of(created)
    assert run.created_by_id == rows_test.user.id
    assert AgentService().can_cancel_conversation_run(
        rows_test.user, conversation.id, created.reply.id
    )

    handed_off = mocker.patch.object(hand_off_trigger_queue, "delay")
    with TestCase.captureOnCommitCallbacks(execute=True):
        run_reply(run)

    assert reply_state(created.reply.id) == ("completed", "", "Done.")
    assert TRIGGER_CONVERSATION_INSTRUCTIONS in received[-1][-1].instructions
    handed_off.assert_not_called()
    rows_test.trigger.refresh_from_db()
    assert (rows_test.trigger.enabled, rows_test.trigger.last_fired_on) == before


@pytest.mark.django_db
def test_a_test_leaves_the_triggers_counts_alone(rows_test):
    rows_test.start()
    handler, since = AgentTriggerHandler(), timezone.now() - timedelta(hours=1)
    assert handler.count_going_replies(rows_test.trigger) == 0
    assert not handler.recent_conversation_times(rows_test.trigger, since)
    assert not handler.recent_agent_conversation_times(rows_test.agent, since)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "who, error", [("user", AgentTestNoAccess), ("identity", AgentTriggerNoAccess)]
)
def test_the_caller_and_the_identity_must_both_read_the_table(
    rows_test, mocker, who, error
):
    blocked = getattr(rows_test, who)
    service_type = LocalBaserowRowsCreatedTriggerServiceType
    mocker.patch.object(
        service_type,
        "can_subject_read",
        lambda self, service, subject, workspace: subject != blocked,
    )
    sampled = mocker.spy(service_type, "get_sample_event_payload")

    with pytest.raises(error):
        rows_test.start()

    sampled.assert_not_called()
    assert not rows_test.agent.conversations.exists()


@pytest.mark.django_db
def test_a_trashed_table_is_told_apart_from_one_the_caller_cannot_read(rows_test):
    TrashHandler.trash(rows_test.user, rows_test.agent.workspace, None, rows_test.table)

    with pytest.raises(SampleEventUnavailable, match="trashed"):
        rows_test.start()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation",
    [
        CreateAgentConversationOperationType,
        CreateAgentMessageOperationType,
        ReadAgentConversationsOperationType,
        ReadAgentConfigurationOperationType,
    ],
)
def test_starting_a_test_needs_to_chat_and_to_read_what_it_shows(
    rows_test, channel, member, mocker, operation
):
    # Realtime delivery independently checks every recipient.
    mocker.patch("baserow.contrib.agent.ws.signals._notify_readers")
    deny(mocker, operation)

    with pytest.raises(PermissionDenied):
        rows_test.start()
    with pytest.raises(PermissionDenied):
        AgentTestService().test_channel(member, channel.agent_id, channel.id, "Hi")

    assert not AgentConversation.objects.exists()


@pytest.mark.django_db
def test_continuing_a_test_needs_to_chat_but_not_to_read_the_configuration(
    new_test, channel, member, mocker
):
    first = new_test("Hi")
    end_reply(first)

    def follow_up() -> AgentMessageCreated:
        return AgentTestService().continue_test(
            member, channel.agent_id, first.conversation.uuid, "And now?"
        )

    deny(mocker, CreateAgentMessageOperationType)
    with pytest.raises(PermissionDenied):
        follow_up()
    mocker.stopall()

    # An Editor chats without it.
    deny(mocker, ReadAgentConfigurationOperationType)
    assert follow_up().message.content == "And now?"


@pytest.mark.django_db
def test_a_follow_up_checks_the_agent_once_it_holds_the_conversation(
    new_test, channel, member, mocker
):
    first = new_test("Hi")
    end_reply(first)
    get_conversation = AgentHandler.get_conversation

    def configured_meanwhile(self, *args, **kwargs) -> AgentConversation:
        conversation = get_conversation(self, *args, **kwargs)
        AgentHandler().update_configuration(channel.agent, instructions="")
        return conversation

    mocker.patch.object(AgentHandler, "get_conversation", configured_meanwhile)

    with pytest.raises(AgentNotReady):
        AgentTestService().continue_test(
            member, channel.agent_id, first.conversation.uuid, "And now?"
        )


@pytest.mark.django_db
def test_a_message_that_cannot_be_resolved_fails_the_test_visibly(rows_test):
    rows_test.trigger.message = "get('trigger.missing"
    rows_test.trigger.save(update_fields=["message"])

    created = rows_test.start()

    assert created.run_id is None
    assert reply_state(created.reply.id)[:2] == ("failed", AGENT_TRIGGER_MESSAGE_FAILED)


@pytest.mark.django_db
def test_a_test_counts_towards_its_owners_reply_limit(rows_test, settings):
    settings.BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_USER = 1
    rows_test.start()

    with pytest.raises(ChatRunLimitReached):
        rows_test.start()

    assert rows_test.agent.conversations.count() == 1


@pytest.mark.django_db
def test_a_waiting_test_stops_once_its_trigger_or_owner_is_gone(rows_test):
    reply_id = rows_test.start().reply.id
    # The trigger is off, which a test allows.
    AgentService().prepare_reply(reply_id)

    workspace = rows_test.agent.workspace
    workspace.workspaceuser_set.filter(user=rows_test.user).delete()
    with pytest.raises(PermissionDenied):
        AgentService().prepare_reply(reply_id)

    TrashHandler.trash(None, workspace, rows_test.agent, rows_test.trigger)
    with pytest.raises(AgentTriggerOff):
        AgentService().prepare_reply(reply_id)


@pytest.mark.django_db
def test_a_channel_test_and_its_follow_up_are_visitor_messages(channel, member, mocker):
    received = respond(mocker)
    channel.enabled = False
    channel.save(update_fields=["enabled"])
    service = AgentTestService()
    first = service.test_channel(member, channel.agent_id, channel.id, "Hi")
    run_reply(run_of(first))
    uuid = first.conversation.uuid

    second = service.continue_test(member, channel.agent_id, uuid, "And now?")
    run_reply(run_of(second))

    assert [created.message.role for created in (first, second)] == ["visitor"] * 2
    assert reply_state(second.reply.id) == ("completed", "", "Done.")
    assert VISITOR_CONVERSATION_INSTRUCTIONS in received[-1][-1].instructions
    channel.refresh_from_db()
    assert not channel.enabled
    with pytest.raises(AgentConversationDoesNotExist):
        AgentVisitorService().get_conversation(channel, uuid)
    with pytest.raises(AgentConversationDoesNotExist):
        AgentVisitorService().send_message(channel, uuid, uuid4(), "Hi")


@pytest.mark.django_db
def test_a_locked_channel_cannot_be_tested(channel, channel_type, member, mocker):
    service = AgentTestService()
    waiting = service.test_channel(member, channel.agent_id, channel.id, "Hi")
    mocker.patch.object(channel_type, "is_deactivated", return_value=True)

    with pytest.raises(AgentChannelTypeNotAvailable):
        service.test_channel(member, channel.agent_id, channel.id, "Hi")
    run_reply(run_of(waiting))

    assert reply_state(waiting.reply.id) == ("failed", "channel_off", "")


@pytest.mark.django_db
def test_only_the_owners_own_test_can_be_continued(rows_test, data_fixture):
    agent = rows_test.agent
    real = data_fixture.create_agent_conversation(user=rows_test.user, agent=agent)
    other = data_fixture.create_user()
    data_fixture.create_user_workspace(user=other, workspace=agent.workspace)
    created = rows_test.start()
    mine = created.conversation
    end_reply(created)
    service = AgentTestService()

    # Asked to approve in it, or reading it once shared: neither makes it theirs.
    mine.participants.add(other)
    for shared in (False, True):
        AgentConversation.objects.filter(id=mine.id).update(shared=shared)
        with pytest.raises(AgentConversationDoesNotExist):
            service.continue_test(other, agent.id, mine.uuid, "Hi")
        with pytest.raises(PermissionDenied):
            AgentService().create_message(other, agent.id, mine.uuid, uuid4(), "Hi")
    with pytest.raises(AgentConversationDoesNotExist):
        service.continue_test(rows_test.user, agent.id, real.uuid, "Hi")

    follow_up = service.continue_test(rows_test.user, agent.id, mine.uuid, "Why?")
    assert (follow_up.message.role, follow_up.message.sender) == (
        "user",
        rows_test.user,
    )
    AgentService().prepare_reply(follow_up.reply.id)


@pytest.mark.django_db
def test_an_approved_call_of_a_test_runs_on_its_owners_authority(held_test):
    created = held_test.created
    assert reply_state(created.reply.id)[0] == "waiting"
    with pytest.raises(AgentConversationWaitingForApproval):
        AgentTestService().continue_test(
            held_test.owner,
            created.conversation.agent_id,
            created.conversation.uuid,
            "And now?",
        )

    run = decide(held_test.approver, created.reply, approved=True)
    assert run.created_by_id == held_test.owner.id
    run_reply(run)

    assert reply_state(created.reply.id) == ("completed", "", "Done.")
    assert row_names(held_test.table) == ["Plan"]


@pytest.mark.django_db
def test_an_approver_cannot_resume_a_test_its_owner_lost_access_to(held_test):
    created = held_test.created
    workspace = created.conversation.agent.workspace
    run = decide(held_test.approver, created.reply, approved=True)
    workspace.workspaceuser_set.filter(user=held_test.owner).delete()

    run_reply(run)

    assert reply_state(created.reply.id)[:2] == ("failed", "not_allowed")
    assert row_names(held_test.table) == []


@pytest.mark.django_db
@pytest.mark.parametrize("asks_anyway", [False, True])
def test_a_test_holds_every_change_action_app_and_web_page_call_at_each_pause(
    email_action, data_fixture, mocker, mailoutbox, asks_anyway
):
    user, agent, action, _, _ = email_action
    table = allow_tools(
        data_fixture,
        agent,
        ("list_tables", "create_rows"),
        ask_first=("create_rows",) if asks_anyway else (),
    )
    ran = []
    _, close = agent_with_mcp_tool(
        data_fixture, agent, mocker, ran, ask_first=asks_anyway
    )
    action.ask_first = asks_anyway
    action.save(update_fields=["ask_first"])
    # A test holds an action and an app's tool even when they only read.
    mocker.patch.object(SMTPEmailAgentActionType, "changes_data", False)
    MCPServerTool.objects.update(changes_data=False)
    download = mocker.patch(
        "baserow.contrib.agent.web_fetch._download", return_value=page("Hi")
    )
    agent.web_fetch_enabled = True
    agent.save(update_fields=["web_fetch_enabled"])
    calls = {
        0: tool_call("list_tables", "call_read"),
        1: tool_call("web_fetch", "call_fetch", url="https://example.com"),
        2: add_row(table),
        3: email_call(action.name),
        4: tool_call(close, "call_app", ticket="T-1"),
        5: ask()[0],
    }
    received = respond(mocker, (calls,), (calls,))
    trigger = data_fixture.create_agent_trigger(agent=agent)
    created = AgentHandler().start_trigger_conversation(trigger, "Tick", tester=user)
    run_reply(run_of(created))
    assert ASK_FIRST_INSTRUCTIONS in received[0][-1].instructions

    for done in (0, 1):
        held = created.reply.approvals.filter(status="pending")
        assert {call.tool_name: call.held_by_test for call in held} == {
            "create_rows": not asks_anyway,
            action.name: not asks_anyway,
            close: not asks_anyway,
            WEB_FETCH_TOOL_NAME: True,
            ASK_PERSON_TOOL_NAME: False,
        }
        assert [
            len(row_names(table)),
            len(mailoutbox),
            len(ran),
            download.call_count,
        ] == [done] * 4
        result = AgentService().decide_approvals(
            user,
            agent.id,
            created.conversation.uuid,
            [
                {"id": call.id, "approved": True}
                | ({"answer": "Acme"} if call.is_question else {})
                for call in held
            ],
        )
        run_reply(ChatRun.objects.get(id=result.run_id))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "approved, still_on, note",
    [
        (False, True, REJECTED_TOOL_CALL_NOTE),
        (True, False, DISALLOWED_TOOL_CALL_NOTE),
    ],
    ids=["rejected", "turned-off"],
)
def test_a_held_page_shows_its_whole_url_and_stays_closed_unless_it_may_open(
    channel, member, mocker, approved, still_on, note
):
    agent = channel.agent
    AgentHandler().update_configuration(agent, web_fetch_enabled=True)
    download = mocker.patch("baserow.contrib.agent.web_fetch._download")
    url = "https://example.com/?q=".ljust(WEB_SEARCH_STEP_QUERY_MAX_LENGTH, "x")
    # One character more is refused without asking, as nobody could read it whole.
    calls = {
        0: tool_call(WEB_FETCH_TOOL_NAME, "call_open", url=" " * 600 + url),
        1: tool_call(WEB_FETCH_TOOL_NAME, "call_refused", url=f"{url}x"),
    }
    received = respond(mocker, (calls,))
    created = AgentTestService().test_channel(member, agent.id, channel.id, "Hi")
    run_reply(run_of(created))
    assert VISITOR_ASK_FIRST_INSTRUCTIONS in received[0][-1].instructions

    read = testing.get_agent_conversation(
        ToolContext(user=member, workspace=agent.workspace),
        agent.id,
        created.conversation.uuid,
    )
    assert read["messages"][-1]["held_calls"] == [
        {"tool": WEB_FETCH_TOOL_NAME, "held_by_test": True, "input": {"url": url}}
    ]

    AgentHandler().update_configuration(agent, web_fetch_enabled=still_on)
    run_reply(decide(member, created.reply, approved=approved))

    download.assert_not_called()
    assert reply_state(created.reply.id) == ("completed", "", "Done.")
    assert [
        part.content
        for message in received[-1]
        for part in message.parts
        if getattr(part, "outcome", None) == "denied"
    ] == [note]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "asks_first, expected",
    [
        # Held anyway, as it follows a call that asks.
        ("create_rows", [("create_rows", False), ("update_rows", False)]),
        ("update_rows", [("create_rows", True), ("update_rows", False)]),
    ],
)
def test_a_change_is_held_by_the_test_unless_it_follows_a_call_that_asks(
    channel, member, data_fixture, mocker, asks_first, expected
):
    table = allow_tools(
        data_fixture,
        channel.agent,
        ("create_rows", "update_rows"),
        ask_first=(asks_first,),
    )
    update = tool_call(
        "update_rows", "call_update", table_id=table.id, rows=[{"id": 1, "Name": "New"}]
    )
    respond(mocker, ({0: add_row(table), 1: update},))

    created = AgentTestService().test_channel(
        member, channel.agent_id, channel.id, "Add a plan"
    )
    run_reply(run_of(created))

    read = testing.get_agent_conversation(
        ToolContext(user=member, workspace=channel.agent.workspace),
        channel.agent_id,
        created.conversation.uuid,
    )
    assert [
        (call["tool"], call["held_by_test"])
        for call in read["messages"][-1]["held_calls"]
    ] == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    "given", [{}, {"trigger_id": 1, "channel_id": 1}, {"content": "Hi"}]
)
def test_the_action_tests_one_thing(rows_test, given):
    with pytest.raises(ValueError):
        action_type_registry.get_by_type(TestAgentActionType).do(
            rows_test.user, rows_test.agent.id, **given
        )


@pytest.mark.django_db
def test_the_action_records_the_test_without_its_content(channel, member, mocker):
    audited = mocker.spy(TestAgentActionType, "send_action_done_signal")
    test: Callable[..., AgentMessageCreated] = action_type_registry.get_by_type(
        TestAgentActionType
    ).do
    started = test(member, channel.agent_id, "Secret", channel_id=channel.id)
    end_reply(started)
    continued = test(
        member,
        channel.agent_id,
        "Secret",
        conversation_uuid=started.conversation.uuid,
    )
    with pytest.raises(ValidationError):
        test(member, channel.agent_id, channel_id=channel.id)

    assert [call.args[1] for call in audited.call_args_list] == [
        {
            "agent_id": channel.agent_id,
            "conversation_id": started.conversation.id,
            "message_id": created.message.id,
            "trigger_id": None,
            "channel_id": channel.id,
        }
        for created in (started, continued)
    ]
