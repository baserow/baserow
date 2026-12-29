from datetime import timedelta
from unittest.mock import ANY, patch
from uuid import uuid4

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest
from rest_framework.response import Response
from rest_framework.test import APIClient

from baserow.contrib.agent.actions import DecideAgentToolApprovalsActionType
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import (
    AgentApplication,
    AgentMessage,
    AgentReplyStatus,
    AgentToolApproval,
)
from baserow.contrib.integrations.mcp.models import (
    MCPServerIntegration,
    MCPServerTool,
)
from baserow.contrib.integrations.mcp.toolset import approval_key
from baserow.core.action.registries import action_type_registry
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import ChatRun, ChatRunStatus
from baserow.core.handler import CoreHandler
from baserow.core.identities.handler import IdentityHandler
from baserow.core.integrations.signals import integration_updated
from baserow.core.models import WorkspaceUser
from baserow.core.signals import application_updated

from .utils import agent_url, new_conversation


def test_reply_statuses_are_run_statuses_plus_waiting():
    assert AgentReplyStatus.values == [*ChatRunStatus.values, "waiting"]


@pytest.fixture
def held_reply(data_fixture, configured_agent, api_user) -> AgentMessage:
    """A reply in the API user's conversation, holding a create and an update."""

    agent = configured_agent(user=api_user)
    conversation = data_fixture.create_agent_conversation(user=api_user, agent=agent)
    data_fixture.create_agent_message(conversation=conversation, content="Add a row")
    reply = data_fixture.create_agent_message(
        conversation=conversation,
        role=AgentMessage.Role.ASSISTANT,
        status=AgentReplyStatus.WAITING,
        content="",
    )
    for tool_name in ("create_rows", "update_rows"):
        data_fixture.create_agent_tool_approval(reply=reply, tool_name=tool_name)
    return reply


def allow_as_identity(
    agent: AgentApplication, tools: list[str], ask_first: list[str]
) -> None:
    """Have the agent act as an identity, with these tools."""

    identity = IdentityHandler().create_identity(
        workspace=agent.workspace, name="Investor"
    )
    AgentHandler().update_configuration(
        agent,
        run_as_subject_type="auth.User",
        run_as_subject_id=identity.id,
        allowed_tools=tools,
        ask_first_tools=ask_first,
    )


def decide(
    api_client: APIClient, reply: AgentMessage, *decisions: dict, **options: bool
) -> Response:
    conversation = reply.conversation
    url = agent_url(
        conversation.agent, "approvals", conversation_uuid=conversation.uuid
    )
    return api_client.post(url, {"decisions": list(decisions), **options})


def statuses(reply: AgentMessage) -> tuple[str, list[str]]:
    reply.refresh_from_db()
    return reply.status, [approval.status for approval in reply.approvals.all()]


@pytest.mark.django_db
def test_the_last_decision_resumes_the_reply_and_each_is_audited_by_tool(
    api_client, api_user, held_reply, mocker
):
    created, updated = held_reply.approvals.all()
    conversation = held_reply.conversation
    audited = mocker.spy(DecideAgentToolApprovalsActionType, "send_action_done_signal")

    partial = decide(api_client, held_reply, {"id": created.id, "approved": True})

    assert (partial.status_code, partial.json()["run_id"]) == (200, None)
    assert statuses(held_reply) == ("waiting", ["approved", "pending"])
    assert not ChatRun.objects.exists()

    last = decide(
        api_client,
        held_reply,
        {"id": updated.id, "approved": False, "reason": "Wrong row"},
    )

    run = ChatRun.objects.get()
    assert run.context == {"reply_id": held_reply.id, "approver_id": api_user.id}
    assert (last.json()["status"], last.json()["run_id"]) == ("running", str(run.id))
    assert last.json()["approvals"] == [
        {
            "id": created.id,
            "step_id": created.step_id,
            "pause": 1,
            "tool": "create_rows",
            "status": "approved",
            "reason": "",
            "answer": "",
            "held_by_test": False,
        },
        {
            "id": updated.id,
            "step_id": updated.step_id,
            "pause": 1,
            "tool": "update_rows",
            "status": "rejected",
            "reason": "Wrong row",
            "answer": "",
            "held_by_test": False,
        },
    ]
    listed = api_client.get(
        agent_url(conversation.agent, "messages", conversation_uuid=conversation.uuid)
    ).json()["results"]
    assert listed[-1] == last.json()
    assert {
        (approval.decided_by_id, approval.decided_on is not None)
        for approval in held_reply.approvals.all()
    } == {(api_user.id, True)}
    params = {
        "agent_id": conversation.agent_id,
        "conversation_id": conversation.id,
        "reply_id": held_reply.id,
        "always_allowed_tools": [],
        "waited_seconds": ANY,
    }
    assert [entry.args[1] for entry in audited.call_args_list] == [
        {**params, "approved": ["create_rows"], "rejected": []},
        {**params, "approved": [], "rejected": ["update_rows"]},
    ]


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=True)
def test_a_decision_sends_its_labelled_tools_and_wait_to_posthog(
    api_client, api_user, data_fixture, held_reply, django_capture_on_commit_callbacks
):
    agent = held_reply.conversation.agent
    data_fixture.create_agent_action(agent=agent, name="Email the boss")
    for tool_name in ("Email the boss", "mcp3_delete_issue"):
        data_fixture.create_agent_tool_approval(reply=held_reply, tool_name=tool_name)
    held_reply.approvals.update(created_on=timezone.now() - timedelta(seconds=30))
    create, update, email, mcp = held_reply.approvals.order_by("id")

    with (
        patch("baserow.core.posthog.capture_user_event") as capture,
        django_capture_on_commit_callbacks(execute=True),
    ):
        decide(
            api_client,
            held_reply,
            {"id": create.id, "approved": True},
            {"id": update.id, "approved": False},
            {"id": email.id, "approved": True},
            {"id": mcp.id, "approved": False},
        )

    capture.assert_called_once_with(
        api_user,
        "decide_agent_tool_approvals",
        {
            "agent_id": agent.id,
            "approved": ["create_rows", "action:smtp_email"],
            "rejected": ["update_rows", "mcp"],
            "always_allowed_tools": [],
            "waited_seconds": pytest.approx(30, abs=5),
            "action_source": "api",
        },
        workspace=agent.workspace,
        session=ANY,
    )


@pytest.mark.django_db
def test_a_waiting_reply_blocks_new_messages_but_not_their_retries(
    api_client, held_reply
):
    conversation = held_reply.conversation
    url = agent_url(conversation.agent, "messages", conversation_uuid=conversation.uuid)
    sent = conversation.messages.get(role=AgentMessage.Role.USER)

    blocked = api_client.post(url, {"uuid": str(uuid4()), "content": "And more"})
    retried = api_client.post(url, {"uuid": str(sent.uuid), "content": sent.content})

    assert (blocked.status_code, blocked.json()["error"]) == (
        409,
        "ERROR_AGENT_CONVERSATION_WAITING_FOR_APPROVAL",
    )
    assert retried.status_code == 200
    assert retried.json()["reply"]["id"] == held_reply.id
    assert conversation.messages.count() == 2
    assert not ChatRun.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("target", ["decided", "other conversation", "missing"])
def test_only_held_calls_still_pending_in_the_waiting_reply_can_be_decided(
    api_client, api_user, data_fixture, held_reply, target
):
    created, updated = held_reply.approvals.all()
    if target == "decided":
        created.status = AgentToolApproval.Status.APPROVED
        created.save()
        target_id = created.id
    elif target == "other conversation":
        target_id = data_fixture.create_agent_tool_approval(user=api_user).id
    else:
        target_id = updated.id + 100

    response = decide(
        api_client,
        held_reply,
        {"id": updated.id, "approved": True},
        {"id": target_id, "approved": True},
    )

    assert (response.status_code, response.json()["error"]) == (
        409,
        "ERROR_AGENT_TOOL_APPROVAL_NOT_PENDING",
    )
    updated.refresh_from_db()
    assert updated.status == AgentToolApproval.Status.PENDING
    assert not ChatRun.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decisions",
    [
        [],
        [{"id": 1, "approved": True, "reason": "Looks right"}],
        [{"id": 1, "approved": False, "reason": "x" * 1001}],
        [{"id": 1, "approved": True}, {"id": 1, "approved": False}],
        [{"id": 1, "approved": True, "note": "Unknown"}],
    ],
    ids=["none", "approval-reason", "long-reason", "duplicate", "unknown-field"],
)
def test_decisions_are_validated(api_client, held_reply, decisions):
    response = decide(api_client, held_reply, *decisions)

    assert (response.status_code, response.json()["error"]) == (
        400,
        "ERROR_REQUEST_BODY_VALIDATION",
    )
    assert statuses(held_reply) == ("waiting", ["pending", "pending"])


def fill_the_workspace(api_client: APIClient, reply: AgentMessage) -> None:
    api_client.post(
        agent_url(reply.conversation.agent, "conversations"), new_conversation()
    )


def unready_the_agent(api_client: APIClient, reply: AgentMessage) -> None:
    agent = reply.conversation.agent
    agent.instructions = ""
    agent.save()


@pytest.mark.django_db
@override_settings(BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_WORKSPACE=1)
@pytest.mark.parametrize(
    "refuse,status_code,error",
    [
        (fill_the_workspace, 429, "ERROR_AGENT_BUSY"),
        (unready_the_agent, 400, "ERROR_AGENT_NOT_READY"),
    ],
    ids=["busy-workspace", "not-ready"],
)
def test_a_refused_resume_keeps_every_held_call_pending(
    api_client, held_reply, refuse, status_code, error
):
    refuse(api_client, held_reply)

    response = decide(
        api_client,
        held_reply,
        *[
            {"id": approval.id, "approved": True}
            for approval in held_reply.approvals.all()
        ],
    )

    assert (response.status_code, response.json()["error"]) == (status_code, error)
    assert statuses(held_reply) == ("waiting", ["pending", "pending"])


@pytest.mark.django_db
def test_pending_approvals_are_counted_per_agent_and_per_conversation(
    data_fixture, api_client, api_user, held_reply
):
    waiting = held_reply.conversation
    agent = waiting.agent
    other_agent = data_fixture.create_agent_application(workspace=agent.workspace)
    idle_agent = data_fixture.create_agent_application(workspace=agent.workspace)
    data_fixture.create_agent_tool_approval(
        reply=held_reply, status=AgentToolApproval.Status.APPROVED
    )
    for conversation in [
        data_fixture.create_agent_conversation(
            user=api_user, agent=agent, trashed=True
        ),
        data_fixture.create_agent_conversation(agent=agent),
        data_fixture.create_agent_conversation(user=api_user, agent=other_agent),
    ]:
        data_fixture.create_agent_tool_approval(conversation=conversation)
    idle = data_fixture.create_agent_conversation(user=api_user, agent=agent)
    url = agent_url(agent, "conversations")

    other_user = data_fixture.create_user()
    counts = agent.get_type().get_pending_counts(
        [api_user, other_user], [agent, other_agent, idle_agent]
    )
    listed = api_client.get(url).json()["results"]
    renamed = api_client.patch(
        agent_url(agent, "conversation", conversation_uuid=waiting.uuid),
        {"title": "Renamed"},
    )

    assert counts == {api_user.id: {agent.id: 2, other_agent.id: 1}}
    assert {item["uuid"]: item["pending_approval_count"] for item in listed} == {
        str(waiting.uuid): 2,
        str(idle.uuid): 0,
    }
    pending = api_client.get(agent_url(agent, "pending_approvals")).json()
    assert pending["count"] == 1
    entry = pending["results"][0]
    assert entry["uuid"] == str(held_reply.uuid)
    assert entry["conversation"]["uuid"] == str(waiting.uuid)
    assert [item["tool"] for item in entry["approvals"]] == [
        "create_rows",
        "update_rows",
    ]
    assert renamed.json()["pending_approval_count"] == 2

    trigger = data_fixture.create_agent_trigger(agent=agent, name="Morning")
    shared = data_fixture.create_agent_conversation(
        agent=agent, owner_user=None, trigger=trigger
    )
    data_fixture.create_agent_tool_approval(conversation=shared)
    pending_url = agent_url(agent, "pending_approvals")
    first = api_client.get(pending_url, {"size": 1}).json()
    assert first["count"] == 2
    shared_data = first["results"][0]["conversation"]
    assert shared_data["uuid"] == str(shared.uuid)
    assert shared_data["shared"] is True
    assert shared_data["trigger_name"] == "Morning"
    assert shared_data["pending_approval_count"] == 1
    assert api_client.get(pending_url, {"size": 1, "page": 2}).json()["results"] == [
        entry
    ]


@pytest.mark.django_db
@pytest.mark.enable_signals(
    "baserow.ws.tasks.broadcast_application_pending_counts.delay"
)
def test_each_decision_sends_the_owner_the_pending_count_left(
    api_user, held_reply, mocker, django_capture_on_commit_callbacks
):
    agent = held_reply.conversation.agent
    broadcast = mocker.patch("baserow.ws.tasks.broadcast_to_users_individual_payloads")
    # Eager Celery would otherwise run the resumed reply.
    mocker.patch.object(ChatRunHandler, "_enqueue")

    for approval in held_reply.approvals.all():
        with django_capture_on_commit_callbacks(execute=True):
            action_type_registry.get_by_type(DecideAgentToolApprovalsActionType).do(
                api_user,
                agent.id,
                held_reply.conversation.uuid,
                [{"id": approval.id, "approved": True}],
            )

    assert [sent.args for sent in broadcast.call_args_list] == [
        (
            {
                str(api_user.id): {
                    "type": "application_pending_count_updated",
                    "application_id": agent.id,
                    "pending_count": left,
                }
            },
        )
        for left in (1, 0)
    ]


@pytest.mark.django_db
def test_always_allow_stops_asking_first_only_for_approved_tools_that_ask_first(
    api_client, api_user, data_fixture, held_reply, mocker
):
    agent = held_reply.conversation.agent
    for tool_name in ("delete_rows", "list_tables"):
        data_fixture.create_agent_tool_approval(reply=held_reply, tool_name=tool_name)
    created, updated, deleted, listed = held_reply.approvals.all()
    allow_as_identity(
        agent,
        ["create_rows", "update_rows", "delete_rows"],
        ["create_rows", "delete_rows"],
    )
    audited = mocker.spy(DecideAgentToolApprovalsActionType, "send_action_done_signal")
    configuration_updated = mocker.spy(application_updated, "send")

    rejected = decide(
        api_client, held_reply, {"id": deleted.id, "approved": False}, always_allow=True
    )

    assert rejected.status_code == 200
    assert audited.call_args.args[1]["always_allowed_tools"] == []
    configuration_updated.assert_not_called()
    audited.reset_mock()
    data_fixture.create_mcp_server_integration(application=agent)

    with CaptureQueriesContext(connection) as queries:
        response = decide(
            api_client,
            held_reply,
            {"id": created.id, "approved": True},
            {"id": updated.id, "approved": True},
            {"id": listed.id, "approved": True},
            always_allow=True,
        )

    assert response.status_code == 200
    # No connected app's call was approved, so none is read.
    mcp_table = MCPServerIntegration._meta.db_table
    assert not any(mcp_table in query["sql"] for query in queries)
    assert AgentHandler().get_tool_configuration(agent) == {
        "allowed_tools": ["create_rows", "update_rows", "delete_rows"],
        "ask_first_tools": ["delete_rows"],
    }
    assert audited.call_args.args[1]["always_allowed_tools"] == ["create_rows"]
    configuration_updated.assert_called_once_with(ANY, application=agent, user=api_user)


@pytest.mark.django_db
def test_always_allow_changes_no_tool_of_a_call_only_its_test_held(
    api_client, held_reply
):
    # The tools ask since the calls were held, when only the test held them.
    agent = held_reply.conversation.agent
    tools = ["create_rows", "update_rows"]
    allow_as_identity(agent, tools, tools)
    held_reply.approvals.filter(tool_name="create_rows").update(held_by_test=True)
    created, updated = held_reply.approvals.all()

    response = decide(
        api_client,
        held_reply,
        {"id": created.id, "approved": True},
        {"id": updated.id, "approved": True},
        always_allow=True,
    )

    assert [item["held_by_test"] for item in response.json()["approvals"]] == [
        True,
        False,
    ]
    assert AgentHandler().get_tool_configuration(agent)["ask_first_tools"] == [
        "create_rows"
    ]


@pytest.mark.django_db
def test_always_allow_stops_an_mcp_tool_asking_first_while_it_is_the_approved_one(
    api_client, data_fixture, held_reply, mocker
):
    agent = held_reply.conversation.agent
    integration = data_fixture.create_mcp_server_integration(application=agent)
    switched_off = data_fixture.create_mcp_server_integration(
        application=agent, enabled=False
    )
    trashed = data_fixture.create_mcp_server_integration(
        application=agent, trashed=True
    )
    tools = [
        MCPServerTool.objects.create(
            integration=server,
            name=name,
            definition_hash="hash",
            enabled=enabled,
            ask_first=True,
            removed=removed,
        )
        for server, name, enabled, removed in (
            (integration, "close_ticket", True, False),
            (integration, "reopen_ticket", True, False),
            (integration, "delete_ticket", True, True),
            (integration, "merge_ticket", False, False),
            (switched_off, "close_ticket", True, False),
            (trashed, "close_ticket", True, False),
        )
    ]
    keys = [approval_key(tool.integration, tool) for tool in tools]
    # The reopen call was approved as a definition the tool no longer has.
    keys[1] = "old"
    for tool, key in zip(tools, keys):
        data_fixture.create_agent_tool_approval(
            reply=held_reply,
            tool_name=f"mcp{tool.integration_id}_{tool.name}",
            tool_key=key,
        )
    close, reopen, *refused = held_reply.approvals.order_by("id")[2:]
    audited = mocker.spy(DecideAgentToolApprovalsActionType, "send_action_done_signal")
    broadcast = mocker.spy(integration_updated, "send")

    response = decide(
        api_client,
        held_reply,
        *({"id": approval.id, "approved": True} for approval in (close, reopen)),
        *({"id": approval.id, "approved": True} for approval in refused),
        always_allow=True,
    )

    assert response.status_code == 200
    assert [
        tool.ask_first
        for tool in MCPServerTool.objects.filter(id__in=[t.id for t in tools]).order_by(
            "id"
        )
    ] == [False, True, True, True, True, True]
    assert audited.call_args.args[1]["always_allowed_tools"] == [close.tool_name]
    broadcast.assert_called_once()
    assert broadcast.call_args.kwargs["integration"].id == integration.id
    assert broadcast.call_args.kwargs["user"] is None


@pytest.mark.django_db
def test_a_removed_member_can_no_longer_send_or_decide(
    api_client, data_fixture, configured_agent
):
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    agent = configured_agent(workspace=workspace)
    conversation = data_fixture.create_agent_conversation(user=member, agent=agent)
    reply = data_fixture.create_agent_message(
        conversation=conversation,
        role=AgentMessage.Role.ASSISTANT,
        status=AgentReplyStatus.WAITING,
        content="",
    )
    approval = data_fixture.create_agent_tool_approval(reply=reply)
    CoreHandler().delete_workspace_user(
        admin, WorkspaceUser.objects.get(workspace=workspace, user=member)
    )
    # A tab the member still has open.
    api_client.credentials(HTTP_AUTHORIZATION=f"JWT {token}")
    url = agent_url(agent, "messages", conversation_uuid=conversation.uuid)

    sent = api_client.post(
        url, {"uuid": str(uuid4()), "content": "And more"}, format="json"
    )
    decided = api_client.post(
        agent_url(agent, "approvals", conversation_uuid=conversation.uuid),
        {"decisions": [{"id": approval.id, "approved": True}]},
        format="json",
    )

    assert (sent.status_code, decided.status_code) == (401, 401)
    assert statuses(reply) == ("waiting", ["pending"])
    assert conversation.messages.count() == 1
