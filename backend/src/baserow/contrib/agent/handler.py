import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.db import DEFAULT_DB_ALIAS, IntegrityError, transaction
from django.db.models import (
    Case,
    Count,
    Exists,
    Max,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
    prefetch_related_objects,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _

from loguru import logger
from pydantic_ai import (
    Conversation,
    ConversationTypeAdapter,
    ToolApproved,
    ToolDenied,
    WebSearchTool,
)

from baserow.contrib.integrations.mcp.exceptions import MCPServerNotConnected
from baserow.contrib.integrations.mcp.handler import MCPServerHandler
from baserow.contrib.integrations.mcp.models import (
    MCPAuthType,
    MCPServerIntegration,
    MCPServerTool,
)
from baserow.contrib.integrations.mcp.toolset import MCPServerSnapshot
from baserow.core.ai_provider.constants import AI_PROVIDER_FEATURE_AI_AGENT
from baserow.core.ai_provider.resolution import ScopedAIProviderState
from baserow.core.chat_runs.constants import ChatRunErrorCode, ChatRunStepStatus
from baserow.core.chat_runs.exceptions import ChatRunLimitReached
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import (
    ACTIVE_CHAT_RUN_STATUSES,
    ChatRun,
    ChatRunStatus,
)
from baserow.core.chat_runs.steps import end_waiting_steps, stop_running_steps
from baserow.core.chat_runs.types import ChatRunStep
from baserow.core.exceptions import SubjectTypeNotExist
from baserow.core.generative_ai.exceptions import GenerativeAITypeDoesNotExist
from baserow.core.generative_ai.registries import generative_ai_model_type_registry
from baserow.core.handler import CoreHandler
from baserow.core.identities.exceptions import IdentityDoesNotExist
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.import_export import delete_unused_identity_definitions
from baserow.core.models import Workspace
from baserow.core.operations import UpdateApplicationOperationType
from baserow.core.registries import subject_type_registry
from baserow.core.trash.handler import TrashHandler
from baserow.core.types import Subject
from baserow.core.user.identity import is_identity
from baserow.core.utils import extract_allowed, remove_unstorable_characters

from .action_tools.handler import AgentActionHandler
from .action_tools.tools import BoundActionTool
from .constants import (
    AGENT_RUN_LIMIT_REACHED,
    AGENT_RUN_TYPE,
    ASK_PERSON_DISMISSED_NOTE,
    ASK_PERSON_TOOL_NAME,
    DEACTIVATED_TOOLS_INSTRUCTIONS,
    DISALLOWED_TOOL_CALL_NOTE,
    HISTORY_MESSAGE_LIMIT,
    REJECTED_TOOL_CALL_NOTE,
    RUN_AS_LOST_TOOL_CALL_NOTE,
    RUN_AS_SUBJECT_TYPES,
    TOOL_CHANGED_CALL_NOTE,
    WEB_FETCH_TOOL_NAME,
    AgentConfigurationErrorCode,
    AgentReadinessState,
    AgentRunAsState,
)
from .exceptions import (
    AgentConversationDoesNotExist,
    AgentMessageConflict,
    AgentNotReady,
    AgentRunAsSubjectDoesNotExist,
    AgentToolApprovalNotPending,
    AgentToolDecisionInvalid,
)
from .models import (
    UNATTENDED_ROLES,
    AgentAllowedTool,
    AgentApplication,
    AgentChannel,
    AgentConversation,
    AgentMessage,
    AgentReplyStatus,
    AgentReplyTranscript,
    AgentToolApproval,
    AgentTrigger,
)
from .registries import agent_tool_type_registry
from .signals import agent_reply_finished
from .triggers.data_providers import trigger_timezone_name
from .triggers.handler import AgentTriggerHandler
from .triggers.overlap import get_overlap_limits
from .types import (
    AgentConfiguration,
    AgentConfigurationUpdated,
    AgentConversationCursor,
    AgentConversationUpdated,
    AgentConversationUser,
    AgentMessageCreated,
    AgentPausedRun,
    AgentReplyRequest,
    AgentReplyResult,
    AgentReplyResume,
    AgentRunAsResolution,
    AgentToolConfiguration,
    AgentToolDecision,
)


def normalize_title(text: str) -> str:
    """Collapse whitespace so a title fits on one line, cut to the stored length."""

    max_length = AgentConversation._meta.get_field("title").max_length
    return " ".join(text.split())[:max_length]


def get_first_title(first_message: str, is_test: bool) -> str:
    """
    :param first_message: The message the conversation opens with.
    :param is_test: Whether the conversation only tests the Agent.
    :return: The title of a new conversation, which says once that it's a test.
    """

    if is_test and not re.match(r"\s*test\b", first_message, re.IGNORECASE):
        first_message = _("Test: %(prompt)s") % {"prompt": first_message}
    return normalize_title(first_message)


class AgentHandler:
    configuration_fields = ["instructions", "provider_type", "model_identifier"]
    conversation_fields = ["title", "pinned"]
    run_as_fields = ["run_as_subject_type", "run_as_subject_id"]
    option_fields = [
        "web_search_enabled",
        "web_fetch_enabled",
        "reasoning_effort",
        "suggested_messages",
    ]

    def get_agent(self, agent_id: int, for_update: bool = False) -> AgentApplication:
        """
        Fetch an Agent that belongs to a workspace.

        :param agent_id: The id of the Agent.
        :param for_update: Whether to lock the Agent until the transaction ends.
        :raises ApplicationDoesNotExist: When the Agent doesn't exist, is trashed or
            has no workspace.
        :return: The Agent.
        """

        # Snapshots keep workspace-less copies of applications. Exclude them because
        # editor permissions need a workspace scope.
        queryset = AgentApplication.objects.filter(workspace__isnull=False)
        if for_update:
            # Lock the parent first to match normal application updates.
            CoreHandler().get_application(
                agent_id,
                base_queryset=queryset.select_for_update(of=("application_ptr",)),
            )
            queryset = queryset.select_for_update(of=("self",))
        return CoreHandler().get_application(agent_id, base_queryset=queryset)

    def get_configuration(
        self,
        agent: AgentApplication,
        provider_state: ScopedAIProviderState | None = None,
    ) -> AgentConfiguration:
        """
        Return the configuration, its readiness and each blocking field error.

        :param agent: The Agent to read.
        :param provider_state: The AI provider state of the Agent's workspace, when
            the caller already loaded it.
        :return: The configuration values, the readiness and the error of
            each field that keeps the Agent from being ready.
        """

        readiness, errors = self.get_configuration_readiness(agent, provider_state)
        run_as = self.resolve_run_as_subject(
            agent.run_as_subject_type, agent.run_as_subject_id, agent.workspace
        )
        deactivated = self.get_deactivated_tools(agent.workspace)
        tools = self.get_tool_configuration(agent, deactivated)
        with_tools = (
            (run_as.status == AgentRunAsState.ACTIVE and bool(tools["allowed_tools"]))
            or self.has_mcp_tools(agent)
            or bool(AgentActionHandler().get_callable_actions(agent))
            or agent.web_fetch_enabled
        )
        web_search_tool = self._get_web_search_tool(agent, with_tools)
        pending = (
            {"allowed_tools": [], "ask_first_tools": []}
            if agent.run_as_subject_type and agent.run_as_subject_id
            else self.get_pending_tool_configuration(agent)
        )
        return AgentConfiguration(
            readiness=readiness,
            instructions=agent.instructions,
            suggested_messages=agent.suggested_messages,
            provider_type=agent.provider_type,
            model_identifier=agent.model_identifier,
            reasoning_effort=agent.reasoning_effort,
            applied_reasoning_effort=(
                None if errors else self.get_applied_reasoning_effort(agent)
            ),
            run_as=run_as,
            **tools,
            pending_tools=pending["allowed_tools"],
            pending_ask_first_tools=pending["ask_first_tools"],
            deactivated_tools=deactivated,
            web_search_enabled=agent.web_search_enabled,
            web_search_available=web_search_tool is not None,
            web_search_blocked_by_tools=web_search_tool is None
            and with_tools
            and self._get_web_search_tool(agent, False) is not None,
            web_fetch_enabled=agent.web_fetch_enabled,
            available_trigger_types=AgentTriggerHandler().available_trigger_types(),
            available_action_types=AgentActionHandler().available_action_types(),
            max_actions=settings.BASEROW_AGENT_MAX_ACTIONS_PER_AGENT,
            max_queued_trigger_runs=settings.AGENT_TRIGGER_MAX_QUEUED_RUNS,
            max_parallel_trigger_runs=settings.AGENT_TRIGGER_MAX_PARALLEL_RUNS,
            errors=errors,
        )

    def get_applied_reasoning_effort(self, agent: AgentApplication) -> str | None:
        """
        Find the reasoning effort replies use with the Agent's model, which can
        differ from the chosen one when the model doesn't accept it.

        :param agent: An Agent with an available provider and model.
        :return: The effort replies send, or None when they use the model's
            default.
        """

        if not agent.reasoning_effort:
            return None
        model_type = generative_ai_model_type_registry.get(agent.provider_type)
        try:
            settings_override = model_type.get_model_settings_override(
                agent.model_identifier, agent.workspace
            )
            model = model_type.get_ai_model(
                agent.model_identifier, agent.workspace, settings_override
            )
        except Exception as exc:
            # Each provider raises its own error for incomplete settings.
            logger.warning(
                "Agent {} model could not be built ({})", agent.id, type(exc).__name__
            )
            return None
        return model_type.get_reasoning_effort(
            agent.model_identifier, model, agent.reasoning_effort
        )

    def _get_web_search_tool(
        self, agent: AgentApplication, with_function_tools: bool
    ) -> WebSearchTool | None:
        """
        Find the web search of the Agent's model, whether or not it's turned on.

        :param agent: The Agent.
        :param with_function_tools: Whether the reply also offers workspace or MCP
            tools.
        :return: The tool, or None when the model can't search the web.
        """

        if not agent.provider_type or not agent.model_identifier:
            return None
        try:
            model_type = generative_ai_model_type_registry.get(agent.provider_type)
        except GenerativeAITypeDoesNotExist:
            return None
        return model_type.get_web_search_tool(
            agent.model_identifier, with_function_tools
        )

    def get_configuration_readiness(
        self,
        agent: AgentApplication,
        provider_state: ScopedAIProviderState | None = None,
    ) -> tuple[AgentReadinessState, dict[str, AgentConfigurationErrorCode]]:
        """
        Evaluate chat readiness without resolving the optional workspace identity.

        :param agent: The Agent whose required configuration is evaluated.
        :param provider_state: The already-loaded provider state, if available.
        :return: The readiness and errors for the required configuration fields.
        """

        errors = {}
        for field in self.configuration_fields:
            if not (getattr(agent, field) or "").strip():
                errors[field] = AgentConfigurationErrorCode.REQUIRED

        models = generative_ai_model_type_registry.get_enabled_models_per_type(
            agent.workspace,
            feature_type=AI_PROVIDER_FEATURE_AI_AGENT,
            state=provider_state,
        )
        if agent.provider_type:
            if agent.provider_type not in models:
                errors["provider_type"] = AgentConfigurationErrorCode.UNAVAILABLE
            if agent.model_identifier and agent.model_identifier not in models.get(
                agent.provider_type, []
            ):
                errors["model_identifier"] = AgentConfigurationErrorCode.UNAVAILABLE

        if AgentConfigurationErrorCode.REQUIRED in errors.values():
            readiness = AgentReadinessState.INCOMPLETE
        elif errors:
            readiness = AgentReadinessState.UNAVAILABLE
        else:
            readiness = AgentReadinessState.READY
        return readiness, errors

    def require_ready(self, agent: AgentApplication) -> None:
        """
        :param agent: The agent, with its workspace.
        :raises AgentNotReady: When its configuration isn't ready, without saying
            why, so no privileged setting diagnostic leaks.
        """

        readiness, _ = self.get_configuration_readiness(agent)
        if readiness != AgentReadinessState.READY:
            raise AgentNotReady

    def get_deactivated_tools(self, workspace: Workspace) -> list[str]:
        """
        :param workspace: The workspace the Agent belongs to.
        :return: The names of the registered tools the workspace can't use, in
            registry order.
        """

        return [
            tool_type.type
            for tool_type in agent_tool_type_registry.get_all()
            if tool_type.is_deactivated(workspace)
        ]

    def get_available_tools(self, deactivated_tools: list[str]) -> list[dict]:
        """
        List every tool an Agent can be allowed to call.

        :param deactivated_tools: The names of the tools the workspace can't use.
        :return: Each registered tool's name, group, whether it changes data, the
            tools it requires and whether it's deactivated, in registration order.
        """

        return [
            {
                "name": tool_type.type,
                "group": tool_type.group,
                "changes_data": tool_type.changes_data,
                "requires": list(tool_type.requires),
                "deactivated": tool_type.type in deactivated_tools,
            }
            for tool_type in agent_tool_type_registry.get_all()
        ]

    def get_stored_tool_configuration(
        self, agent: AgentApplication
    ) -> AgentToolConfiguration:
        """Read the Agent's saved grants, including temporarily locked tools."""

        if not agent.run_as_subject_type or not agent.run_as_subject_id:
            return {"allowed_tools": [], "ask_first_tools": []}
        ask_first = {tool.name: tool.ask_first for tool in agent.allowed_tools.all()}
        allowed_tools = [
            name for name in agent_tool_type_registry.get_types() if name in ask_first
        ]
        return {
            "allowed_tools": allowed_tools,
            "ask_first_tools": [name for name in allowed_tools if ask_first[name]],
        }

    def filter_tool_choices(
        self, allowed_tools: list[str], ask_first_tools: list[str]
    ) -> AgentToolConfiguration:
        """
        Keep the registered tools, in registry order, and ask first only for the
        allowed ones.

        :param allowed_tools: Tool names, possibly no longer registered.
        :param ask_first_tools: The names of those that wait for the owner.
        :return: The tool configuration that can be applied.
        """

        allowed = [
            name
            for name in agent_tool_type_registry.get_types()
            if name in set(allowed_tools)
        ]
        return {
            "allowed_tools": allowed,
            "ask_first_tools": [name for name in allowed if name in ask_first_tools],
        }

    def get_pending_tool_configuration(
        self, agent: AgentApplication
    ) -> AgentToolConfiguration:
        """
        :param agent: The Agent to read.
        :return: The tool choices an imported Agent applies when an identity is
            first picked, or empty lists.
        """

        pending = agent.pending_tool_choices or {}
        return self.filter_tool_choices(
            pending.get("allowed_tools") or [], pending.get("ask_first_tools") or []
        )

    def get_exported_tool_configuration(
        self, agent: AgentApplication
    ) -> AgentToolConfiguration:
        """
        The tool choices a copy of the Agent carries: its tools, or the pending
        choices of an imported Agent that has no identity yet.

        :param agent: The Agent to export.
        :return: The allowed and ask first tool names.
        """

        if agent.run_as_subject_type and agent.run_as_subject_id:
            return self.get_stored_tool_configuration(agent)
        return self.get_pending_tool_configuration(agent)

    def get_tool_configuration(
        self, agent: AgentApplication, deactivated: list[str] | None = None
    ) -> AgentToolConfiguration:
        """Return only the saved grants available under the workspace licence."""

        stored = self.get_stored_tool_configuration(agent)
        if not stored["allowed_tools"]:
            return stored
        if deactivated is None:
            deactivated = self.get_deactivated_tools(agent.workspace)
        return {
            "allowed_tools": [
                name for name in stored["allowed_tools"] if name not in deactivated
            ],
            "ask_first_tools": [
                name for name in stored["ask_first_tools"] if name not in deactivated
            ],
        }

    def set_allowed_tools(
        self,
        agent: AgentApplication,
        names: list[str],
        ask_first_names: list[str] | None = None,
    ) -> None:
        """
        Let the Agent call exactly these tools.

        :param agent: The Agent to update.
        :param names: Registered tool names.
        :param ask_first_names: The allowed tools that wait for the owner's
            approval. When None, tools that stay allowed keep their setting and
            newly allowed tools ask first when they change data.
        """

        agent.allowed_tools.exclude(name__in=names).delete()
        AgentAllowedTool.objects.bulk_create(
            [
                AgentAllowedTool(
                    agent=agent,
                    name=name,
                    ask_first=agent_tool_type_registry.get(name).changes_data,
                )
                for name in names
            ],
            ignore_conflicts=True,
        )
        if ask_first_names is not None:
            # A Q over an empty list makes Django skip the whole update.
            agent.allowed_tools.update(
                ask_first=Case(
                    When(name__in=ask_first_names, then=Value(True)),
                    default=Value(False),
                )
            )

    def stop_asking_first(
        self, agent: AgentApplication, tool_names: Iterable[str]
    ) -> list[str]:
        """
        Let allowed tools run without waiting for the owner's approval.

        :param agent: The Agent, locked like for a configuration update.
        :param tool_names: The tools to stop asking first. Those that aren't allowed
            or don't ask first are skipped.
        :return: The names of the tools that stopped asking first, in registry
            order.
        """

        requested = set(tool_names)
        stopped = [
            name
            for name in self.get_tool_configuration(agent)["ask_first_tools"]
            if name in requested
        ]
        if stopped:
            agent.allowed_tools.filter(name__in=stopped).update(ask_first=False)
            agent.save(update_fields=["updated_on"])
        return stopped

    def get_run_as_subject(
        self,
        subject_type: str | None,
        subject_id: int | None,
        include_trash: bool = False,
    ) -> Subject | None:
        """
        Resolve the subject an Agent runs as from its stored type and id.

        :param subject_type: The stored subject type, or None.
        :param subject_id: The stored subject id, or None.
        :param include_trash: Whether a trashed subject is returned, only to report
            why the Agent can't use it.
        :return: The subject, or None when none is set or it no longer exists.
        """

        if not subject_type or subject_id is None:
            return None
        try:
            return subject_type_registry.get_subject(
                subject_type, subject_id, include_trash=include_trash
            )
        except SubjectTypeNotExist:
            return None

    def resolve_run_as_subject(
        self,
        subject_type: str | None,
        subject_id: int | None,
        workspace: Workspace | None,
    ) -> AgentRunAsResolution:
        """
        Resolve a saved identity without confusing unavailable access with no access.

        :param subject_type: The saved subject type, or None.
        :param subject_id: The saved subject id, or None.
        :param workspace: The Agent's workspace.
        :return: The explicit availability state. Only allowed subjects from this
            workspace carry their object and name, including recoverable trash.
        """

        if subject_type is None and subject_id is None:
            return AgentRunAsResolution(AgentRunAsState.UNSET, subject_type, subject_id)
        missing = AgentRunAsResolution(
            AgentRunAsState.MISSING, subject_type, subject_id
        )
        if (
            subject_type not in RUN_AS_SUBJECT_TYPES
            or subject_id is None
            or workspace is None
            or workspace.trashed
        ):
            return missing
        subject = self.get_run_as_subject(subject_type, subject_id, include_trash=True)
        if not is_identity(subject) or not subject.is_active:
            return missing
        try:
            identity_workspace = IdentityHandler.get_workspace(subject)
        except IdentityDoesNotExist:
            return missing
        if identity_workspace.id != workspace.id:
            return missing
        return AgentRunAsResolution(
            AgentRunAsState.TRASHED
            if subject.profile.trashed
            else AgentRunAsState.ACTIVE,
            subject_type,
            subject_id,
            subject,
            subject_type_registry.get(subject_type).get_display_name(subject),
        )

    def get_usable_run_as_subject(
        self, subject_type: str | None, subject_id: int | None, workspace: Workspace
    ) -> Subject | None:
        """
        Return the subject if an Agent in the workspace may act as it.

        :param subject_type: The subject type.
        :param subject_id: The subject id.
        :param workspace: The workspace of the Agent.
        :return: The subject, or None if its saved reference is not active.
        """

        resolution = self.resolve_run_as_subject(subject_type, subject_id, workspace)
        return (
            resolution.subject if resolution.status == AgentRunAsState.ACTIVE else None
        )

    def get_run_identity(self, agent: AgentApplication) -> Subject | None:
        """
        :param agent: The Agent, with its workspace.
        :return: The Agent's run identity when the Agent may act as it now, or
            None when it has none or the identity is trashed or gone.
        """

        return self.get_usable_run_as_subject(
            agent.run_as_subject_type, agent.run_as_subject_id, agent.workspace
        )

    def update_configuration(
        self, agent: AgentApplication, **values: str | int | list[str] | None
    ) -> AgentConfigurationUpdated:
        """
        Save part of the configuration, accepting blank values as a draft.

        :param agent: The Agent to update.
        :param values: The configuration values to set, by field name,
            ``allowed_tools``, the names of all the tools the Agent may call, and
            ``ask_first_tools``, those of them that wait for the owner's approval.
            The caller must validate their types, lengths and tool names
            beforehand, and pass the run-as type and id together and
            ``ask_first_tools`` only with ``allowed_tools``. Clearing the identity
            clears tools; without a selected identity, submitted tools remain off.
            Unknown field names are ignored.
        :raises AgentRunAsSubjectDoesNotExist: When the Agent can't act as the
            given subject.
        :return: The Agent, its original and new configuration values, and the
            resolved resulting configuration.
        """

        allowed_tools = values.get("allowed_tools")
        had_run_as = bool(agent.run_as_subject_type and agent.run_as_subject_id)
        ask_first_tools = values.get("ask_first_tools")
        allowed_fields = [
            *self.configuration_fields,
            *self.run_as_fields,
            *self.option_fields,
        ]
        values = extract_allowed(values, allowed_fields)
        run_as = [values.get(field) for field in self.run_as_fields]
        if any(run_as) and not self.get_usable_run_as_subject(*run_as, agent.workspace):
            raise AgentRunAsSubjectDoesNotExist()
        stored_tools = self.get_stored_tool_configuration(agent)
        original_values = {
            **{field: getattr(agent, field) for field in allowed_fields},
            **stored_tools,
        }
        changed_fields = []
        for field, value in values.items():
            if field in ("provider_type", "model_identifier", "reasoning_effort"):
                value = (value or "").strip() or None
            if getattr(agent, field) != value:
                setattr(agent, field, value)
                changed_fields.append(field)
        has_run_as = bool(agent.run_as_subject_type and agent.run_as_subject_id)
        tools_sent = allowed_tools is not None
        if not had_run_as and has_run_as and not tools_sent:
            # An imported Agent turns on the tools it was set up with.
            pending = self.get_pending_tool_configuration(agent)
            if pending["allowed_tools"]:
                allowed_tools = pending["allowed_tools"]
                ask_first_tools = pending["ask_first_tools"]
        if not has_run_as or (not had_run_as and allowed_tools is None):
            # No workspace access deliberately turns tools off. Selecting an
            # identity later must not reactivate old default tool rows.
            allowed_tools, ask_first_tools = [], None
        # Tools without an identity stay off, so sending them keeps the pending
        # ones. Once there's an identity they were applied or replaced.
        if agent.pending_tool_choices is not None and has_run_as:
            agent.pending_tool_choices = None
            changed_fields.append("pending_tool_choices")
        # The Agent got an identity, so it stops waiting for the one it came with.
        definition_id = agent.identity_definition_id if has_run_as else None
        if definition_id is not None:
            agent.identity_definition = None
            changed_fields.append("identity_definition")
        tools_changed = allowed_tools is not None and (
            set(allowed_tools) != set(original_values["allowed_tools"])
            or (
                ask_first_tools is not None
                and set(ask_first_tools) != set(original_values["ask_first_tools"])
            )
        )
        if changed_fields or tools_changed:
            agent.save(update_fields=[*changed_fields, "updated_on"])
        if definition_id is not None:
            delete_unused_identity_definitions([definition_id])
        if tools_changed or not has_run_as or not had_run_as:
            self.set_allowed_tools(agent, allowed_tools, ask_first_tools)
            stored_tools = self.get_stored_tool_configuration(agent)
        configuration = self.get_configuration(agent)
        return AgentConfigurationUpdated(
            agent=agent,
            original_values=original_values,
            new_values={
                **{field: getattr(agent, field) for field in allowed_fields},
                **stored_tools,
            },
            configuration=configuration,
        )

    def list_conversations(
        self,
        agent: AgentApplication,
        user: AbstractUser,
        cursor: AgentConversationCursor | None = None,
        pinned: bool | None = None,
        has_pending_approvals: bool | None = None,
        shared: bool | None = None,
        started_by_trigger: bool | None = None,
        started_by_channel: bool | None = None,
        last_reply_failed: bool | None = None,
    ) -> QuerySet[AgentConversation]:
        """
        Return the conversations the user sees in the agent: the private ones they
        take part in and the shared ones.

        :param agent: The agent the conversations belong to.
        :param user: The user whose private conversations are included.
        :param cursor: The last conversation of the previous page, to continue after.
        :param pinned: Only pinned or unpinned conversations, or both when omitted.
        :param has_pending_approvals: Only conversations with or without pending calls.
        :param shared: Only shared or private conversations, or both when omitted.
        :param started_by_trigger: Only conversations a trigger started or not, or
            both when omitted.
        :param started_by_channel: Only conversations a channel started or not, or
            both when omitted.
        :param last_reply_failed: Only conversations whose latest reply failed or
            not, or both when omitted.
        :return: The conversations, pinned first, then most recently active, with
            their trigger and owner, and the participants of each private one.
        """

        conversations = (
            AgentConversation.objects.filter(self._visible_to(user, agent), agent=agent)
            .select_related("trigger__service", "owner_user")
            .prefetch_related("participants")
        )
        if pinned is not None:
            conversations = conversations.filter(pinned=pinned)
        if shared is not None:
            conversations = conversations.filter(shared=shared)
        if started_by_trigger is not None:
            conversations = conversations.filter(started_by_trigger=started_by_trigger)
        if started_by_channel is not None:
            conversations = conversations.filter(started_by_channel=started_by_channel)
        if last_reply_failed is not None:
            failed = Q(latest_reply_status=AgentReplyStatus.FAILED)
            conversations = conversations.annotate(
                latest_reply_status=self._latest_reply_status()
            ).filter(failed if last_reply_failed else ~failed)
        if has_pending_approvals is not None:
            pending = Exists(
                self._pending_approvals().filter(reply__conversation_id=OuterRef("pk"))
            )
            conversations = conversations.filter(
                pending if has_pending_approvals else ~pending
            )
        if cursor is not None:
            conversations = conversations.filter(cursor.get_filter("updated_on"))
        return conversations

    def get_shared_change_operations(
        self, conversation: AgentConversation
    ) -> list[str]:
        """
        :param conversation: The conversation a user changes, stops or restores.
        :return: The operations needed on the agent on top of the conversation's
            own: a shared conversation is the agent's record, so changing it needs
            the access of a configuration update.
        """

        return [UpdateApplicationOperationType.type] if conversation.shared else []

    @staticmethod
    def _visible_to(user: AbstractUser, agent: AgentApplication | None = None) -> Q:
        """
        :param user: The user reading conversations.
        :param agent: The agent read, when it's one. A template shows only its
            examples, whoever reads it.
        :return: The filter keeping the private conversations the user takes part
            in and the shared ones.
        """

        if agent is not None and agent.workspace.has_template():
            return Q(shared=True, pinned=True, is_example=True)
        membership = AgentConversation.participants.through.objects.filter(
            agentconversation_id=OuterRef("pk"), user_id=user.id
        )
        return Q(shared=True) | Q(Exists(membership))

    def get_conversation(
        self,
        agent: AgentApplication,
        user: AbstractUser,
        uuid: UUID,
        for_update: bool = False,
    ) -> AgentConversation:
        """
        Return a conversation the user sees in the agent: their own or a shared one.

        :param agent: The agent the conversation belongs to.
        :param user: The user reading the conversation.
        :param uuid: The uuid of the conversation.
        :param for_update: Whether to lock the conversation until the transaction ends.
        :raises AgentConversationDoesNotExist: When the conversation doesn't exist,
            also when it belongs to another agent or the user doesn't see it.
        :return: The conversation, with the agent it was found in.
        """

        queryset = AgentConversation.objects.filter(self._visible_to(user, agent))
        if for_update:
            queryset = queryset.select_for_update(of=("self",))
        try:
            conversation = queryset.get(uuid=uuid, agent=agent)
        except AgentConversation.DoesNotExist as exc:
            raise AgentConversationDoesNotExist from exc
        # The user may have left while this transaction waited for the row lock.
        if (
            for_update
            and not conversation.shared
            and not conversation.participants.filter(id=user.id).exists()
        ):
            raise AgentConversationDoesNotExist
        conversation.agent = agent
        return conversation

    def get_channel_conversation(
        self, channel: AgentChannel, uuid: UUID, for_update: bool = False
    ) -> AgentConversation:
        """
        Return a conversation a visitor started through a channel, never a member's
        test of it.

        :param channel: The channel the conversation belongs to.
        :param uuid: The uuid of the conversation.
        :param for_update: Whether to lock the conversation until the transaction ends.
        :raises AgentConversationDoesNotExist: When the channel has no untrashed
            conversation with this uuid.
        :return: The conversation, with its agent and workspace.
        """

        queryset = AgentConversation.objects.select_related("agent__workspace").filter(
            is_test=False
        )
        if for_update:
            queryset = queryset.select_for_update(of=("self",))
        try:
            return queryset.get(uuid=uuid, channel=channel)
        except AgentConversation.DoesNotExist as exc:
            raise AgentConversationDoesNotExist from exc

    def update_conversation(
        self, conversation: AgentConversation, **values: str | bool
    ) -> AgentConversationUpdated:
        """
        Update a conversation's own values without changing its last activity time.

        :param conversation: The conversation to update.
        :param values: The values to set, by field name. A title is normalized like
            a first message's. Unknown field names are ignored.
        :return: The conversation with the original and new values of the fields
            that changed.
        """

        values = extract_allowed(values, self.conversation_fields)
        if "title" in values:
            values["title"] = normalize_title(values["title"])
        new_values = {
            field: value
            for field, value in values.items()
            if value != getattr(conversation, field)
        }
        original_values = {field: getattr(conversation, field) for field in new_values}
        for field, value in new_values.items():
            setattr(conversation, field, value)
        if new_values:
            conversation.save(update_fields=list(new_values))
        return AgentConversationUpdated(conversation, original_values, new_values)

    def share_conversation(
        self, conversation: AgentConversation
    ) -> AgentConversationUpdated:
        """
        Share a private conversation for good: once others may have read it,
        making it private again wouldn't take back what they saw.

        :param conversation: The conversation, locked.
        :return: The conversation with the new values, none when it was shared.
        """

        if conversation.shared:
            return AgentConversationUpdated(conversation, {}, {})
        conversation.shared = True
        conversation.save(update_fields=["shared"])
        return AgentConversationUpdated(
            conversation, {"shared": False}, {"shared": True}
        )

    def delete_conversation(
        self, user: AbstractUser, conversation: AgentConversation
    ) -> None:
        """
        Trash a conversation and stop the reply still being written in it.

        :param user: The user deleting the conversation.
        :param conversation: The conversation, locked so no new reply can start.
        """

        agent = conversation.agent
        TrashHandler.trash(user, agent.workspace, agent, conversation)
        self._stop_active_run(conversation)

    def delete_conversation_forever(self, conversation: AgentConversation) -> None:
        """
        Delete a conversation and stop the reply still being written in it.

        :param conversation: The conversation, locked so no new reply can start.
        """

        self._stop_active_run(conversation)
        # A queryset delete keeps the instance's id for the action and signals.
        AgentConversation.objects.filter(id=conversation.id).delete()

    def leave_conversations_of_workspace(
        self, workspace_id: int, user_id: int
    ) -> list[AgentConversation]:
        """
        Take a person out of the private conversations they were asked into in a
        workspace they left, and delete those nobody is left in. The ones they
        own are kept, as they were before others could be asked in.

        :param workspace_id: The id of the workspace the person left.
        :param user_id: The id of the person.
        :return: The conversations others still take part in, with their agent.
        """

        Participant = AgentConversation.participants.through
        memberships = Participant.objects.filter(
            user_id=user_id,
            agentconversation__agent__workspace_id=workspace_id,
            agentconversation__shared=False,
        ).exclude(agentconversation__owner_user_id=user_id)
        conversation_ids = list(
            memberships.values_list("agentconversation_id", flat=True)
        )
        memberships.delete()
        kept = []
        for conversation in (
            AgentConversation.objects_and_trash.filter(id__in=conversation_ids)
            .annotate(
                joined=Exists(
                    Participant.objects.filter(agentconversation_id=OuterRef("pk"))
                )
            )
            .select_related("agent__workspace")
        ):
            if conversation.joined:
                kept.append(conversation)
            else:
                self.delete_conversation_forever(conversation)
        return kept

    def _stop_active_run(self, conversation: AgentConversation) -> None:
        """
        :param conversation: The conversation being removed.
        """

        run = ChatRunHandler().get_active_run(AGENT_RUN_TYPE, conversation.id)
        if run is not None:
            # Runs are locked before their conversation, so stop it after commit.
            transaction.on_commit(
                lambda: ChatRunHandler().request_cancel(run.id), robust=True
            )

    def get_creation_retry(
        self,
        agent: AgentApplication,
        owner: AbstractUser | None,
        uuid: UUID,
        message_uuid: UUID | None,
        content: str,
        channel: AgentChannel | None = None,
    ) -> AgentMessageCreated | None:
        """
        Return the first message already accepted for a conversation uuid.

        :param agent: The agent the conversation is created in.
        :param owner: The user creating the conversation, or None for a channel's.
        :param uuid: The uuid of the conversation.
        :param message_uuid: The uuid of the first message, or None when the
            server picked it.
        :param content: The content of the first message.
        :param channel: The channel a visitor creates the conversation through.
        :raises AgentConversationDoesNotExist: When the uuid belongs to another
            owner's, channel's or agent's conversation, or to a deleted one.
        :raises AgentMessageConflict: When the conversation was created with another
            first message.
        :return: The conversation, its first message, its reply and the run writing
            it, or None when nothing was accepted with this uuid before.
        """

        conversation = AgentConversation.objects_and_trash.filter(uuid=uuid).first()
        if conversation is None:
            return None
        return self._get_first_message_retry(
            conversation, agent, owner, message_uuid, content, channel
        )

    def _get_first_message_retry(
        self,
        conversation: AgentConversation,
        agent: AgentApplication,
        owner: AbstractUser | None,
        message_uuid: UUID | None,
        content: str,
        channel: AgentChannel | None = None,
    ) -> AgentMessageCreated:
        """Validate an existing identifier, also one a racing request just created."""

        if (
            conversation.trashed
            or conversation.agent_id != agent.id
            or conversation.owner_user_id != (owner.id if owner else None)
            or conversation.channel_id != (channel.id if channel else None)
            or (
                owner is not None
                and not conversation.participants.filter(id=owner.id).exists()
            )
        ):
            raise AgentConversationDoesNotExist
        message = conversation.messages.order_by("id").first()
        if (
            message is None
            or (message_uuid is not None and message.uuid != message_uuid)
            or message.content != content
        ):
            raise AgentMessageConflict
        return self._accepted(conversation, message)

    def _accepted(
        self, conversation: AgentConversation, message: AgentMessage
    ) -> AgentMessageCreated:
        """
        Return an already accepted message with the reply created right after it,
        and the run still writing that reply. The run is read first: a run's end
        saves its reply in the same transaction, so the reply read next is never
        still running without its run.

        :param conversation: The conversation of the message.
        :param message: The accepted message.
        :return: The conversation, the message, its reply, the run writing that reply
            and the conversation's current run.
        """

        runs = self.get_active_reply_runs(conversation)
        reply = conversation.messages.filter(id__gt=message.id).order_by("id").first()
        if reply is not None and reply.role != AgentMessage.Role.ASSISTANT:
            reply = None
        run_id = runs.get(reply.id) if reply else None
        return AgentMessageCreated(
            conversation,
            message,
            reply,
            run_id=run_id,
            conversation_run_id=next(iter(runs.values()), None),
            created=False,
        )

    def create_conversation(
        self,
        agent: AgentApplication,
        user: AbstractUser,
        uuid: UUID,
        message_uuid: UUID,
        content: str,
        is_test: bool = False,
    ) -> AgentMessageCreated:
        """
        Create a private conversation, titled after its first message.

        :param agent: The agent to create the conversation in.
        :param user: The user who owns the conversation.
        :param uuid: The uuid of the conversation.
        :param message_uuid: The uuid of the first message.
        :param content: The content of the first message.
        :param is_test: Whether it only tests the Agent, so every call that can
            change or send data asks first.
        :raises AgentConversationDoesNotExist: When a concurrent request created a
            conversation with this uuid for another owner or agent.
        :raises AgentMessageConflict: When a concurrent request created it with
            another first message.
        :return: The conversation, its first message and its reply, and whether they
            are new.
        """

        try:
            with transaction.atomic():
                conversation = AgentConversation.objects.create(
                    uuid=uuid,
                    agent=agent,
                    owner_user=user,
                    title=get_first_title(content, is_test),
                    is_test=is_test,
                )
                conversation.participants.add(user)
        except IntegrityError:
            # A concurrent request created this uuid after the retry check.
            return self._get_first_message_retry(
                AgentConversation.objects_and_trash.get(uuid=uuid),
                agent,
                user,
                message_uuid,
                content,
            )
        return self._add_message(conversation, content, uuid=message_uuid, sender=user)

    def _create_unattended_conversation(
        self,
        agent: AgentApplication,
        uuid: UUID,
        content: str,
        tester: AbstractUser | None,
        **origin: AgentTrigger | AgentChannel | bool,
    ) -> AgentConversation:
        """
        :param agent: The agent the conversation belongs to.
        :param uuid: The uuid of the conversation.
        :param content: The first message, which the title is taken from.
        :param tester: The person whose private test it is, or None for a shared
            conversation of a real event or visitor.
        :param origin: The fields saying which trigger or channel started it.
        :return: The conversation, without messages.
        """

        conversation = AgentConversation.objects.create(
            uuid=uuid,
            agent=agent,
            title=get_first_title(content, is_test=tester is not None),
            owner_user=tester,
            shared=tester is None,
            is_test=tester is not None,
            **origin,
        )
        if tester is not None:
            conversation.participants.add(tester)
        return conversation

    def start_trigger_conversation(
        self,
        trigger: AgentTrigger,
        content: str,
        failure: str | None = None,
        start_run: bool = True,
        queue_on_run_limit: bool = False,
        tester: AbstractUser | None = None,
    ) -> AgentMessageCreated:
        """
        Start a conversation from a trigger's resolved message, titled after it,
        with an unattended run writing the reply. It's shared, or private to its
        tester. A workspace at its maximum of replies running queues the reply when
        asked, or fails it with ``chat_run_limit_reached`` instead of raising:
        nobody can retry a trigger's message, so the list shows why it wasn't
        answered. A test has someone who can, so it raises.

        :param trigger: The trigger that fired, with its agent.
        :param content: The resolved trigger message.
        :param failure: The error code failing the reply instead of running it, or
            None.
        :param start_run: Whether the run starts now; without it the reply is
            queued until the trigger's previous reply ends.
        :param queue_on_run_limit: Whether a reply the workspace's run limit holds
            back is queued instead of failed.
        :param tester: The person whose private test the conversation is, or None
            when the trigger really fired.
        :raises ChatRunLimitReached: When a reply limit is reached in a test.
        :return: The new conversation, its trigger message, its reply and the run
            writing it, if any.
        """

        conversation = self._create_unattended_conversation(
            trigger.agent,
            uuid4(),
            content,
            tester,
            started_by_trigger=True,
            trigger=trigger,
        )
        return self._add_message(
            conversation,
            content,
            role=AgentMessage.Role.TRIGGER,
            raise_on_run_limit=tester is not None,
            failure=failure,
            start_run=start_run,
            queue_on_run_limit=queue_on_run_limit,
        )

    def get_message_retry(
        self,
        conversation: AgentConversation,
        uuid: UUID,
        content: str,
        sender: AbstractUser | None,
    ) -> AgentMessageCreated | None:
        """
        Return the message already accepted for a message uuid.

        :param conversation: The conversation the message is sent to.
        :param uuid: The uuid of the message.
        :param content: The content of the message.
        :param sender: The user sending the message, or None for a visitor.
        :raises AgentMessageConflict: When the uuid was accepted with other content
            or from another sender.
        :return: The conversation, the accepted message, its reply and the run
            writing it, or None when nothing was accepted with this uuid before.
        """

        message = conversation.messages.filter(uuid=uuid).first()
        if message is None:
            return None
        role = AgentMessage.Role.USER if sender else AgentMessage.Role.VISITOR
        if (
            message.content != content
            or message.role != role
            or message.sender_id != (sender.id if sender else None)
        ):
            raise AgentMessageConflict
        return self._accepted(conversation, message)

    def create_message(
        self,
        conversation: AgentConversation,
        uuid: UUID,
        content: str,
        sender: AbstractUser,
    ) -> AgentMessageCreated:
        """
        Add a user message with an empty reply, and start the run writing it.

        Call it in the transaction that checked the message, so a refused reply
        saves nothing.

        :param conversation: The conversation to add the message to.
        :param uuid: The uuid of the message.
        :param content: The content of the message.
        :param sender: The user sending the message.
        :return: The conversation, the new message, its reply and the run writing
            it.
        """

        conversation.save(update_fields=["updated_on"])
        return self._add_message(conversation, content, uuid=uuid, sender=sender)

    def start_channel_conversation(
        self,
        channel: AgentChannel,
        uuid: UUID,
        content: str,
        tester: AbstractUser | None = None,
    ) -> AgentMessageCreated:
        """
        Start a conversation from a visitor's first message through a channel,
        titled after it, with a run writing the reply. It's shared with no member
        behind the run, or private to its tester, who the run belongs to. Call it
        in a transaction, so a refused reply saves nothing.

        :param channel: The channel the visitor writes through, with its agent.
        :param uuid: The uuid of the conversation.
        :param content: The visitor's first message.
        :param tester: The person whose private test the conversation is, or None
            for a real visitor's.
        :raises AgentConversationDoesNotExist: When a concurrent request created a
            conversation with this uuid elsewhere.
        :raises AgentMessageConflict: When a concurrent request created it with
            another first message.
        :raises ChatRunLimitReached: When a reply limit is reached; the visitor
            can send the message again.
        :return: The conversation, the visitor's message, its reply and the run
            writing it, and whether they are new.
        """

        try:
            with transaction.atomic():
                conversation = self._create_unattended_conversation(
                    channel.agent,
                    uuid,
                    content,
                    tester,
                    started_by_channel=True,
                    channel=channel,
                )
        except IntegrityError:
            # A concurrent request created this uuid after the retry check.
            return self._get_first_message_retry(
                AgentConversation.objects_and_trash.get(uuid=uuid),
                channel.agent,
                tester,
                None,
                content,
                channel,
            )
        return self._add_message(conversation, content, role=AgentMessage.Role.VISITOR)

    def create_visitor_message(
        self, conversation: AgentConversation, uuid: UUID, content: str
    ) -> AgentMessageCreated:
        """
        Add another visitor message with an empty reply, and start the run
        writing it.

        Call it in the transaction that locked the conversation, so a refused
        reply saves nothing.

        :param conversation: The conversation a channel started, with its agent.
        :param uuid: The uuid of the message.
        :param content: The content of the message.
        :raises ChatRunAlreadyActive: When the agent is still replying in this
            conversation.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The conversation, the new message, its reply and the run writing
            it.
        """

        conversation.save(update_fields=["updated_on"])
        return self._add_message(
            conversation, content, role=AgentMessage.Role.VISITOR, uuid=uuid
        )

    def _add_message(
        self,
        conversation: AgentConversation,
        content: str,
        role: AgentMessage.Role = AgentMessage.Role.USER,
        uuid: UUID | None = None,
        sender: AbstractUser | None = None,
        raise_on_run_limit: bool = True,
        failure: str | None = None,
        start_run: bool = True,
        queue_on_run_limit: bool = False,
    ) -> AgentMessageCreated:
        """
        Add the message and its empty reply, and start the run writing it.

        :param conversation: The conversation to add the message to.
        :param content: The content of the message.
        :param role: Who sent the message: a person, a trigger or a visitor.
        :param uuid: The client's uuid of the message, or None for a new one.
        :param sender: The person sending the message, whom the reply answers, or
            None for a trigger or a visitor.
        :param raise_on_run_limit: Whether a reached reply limit raises, or fails
            the reply with ``chat_run_limit_reached``.
        :param failure: The error code failing the reply instead of running or
            queueing it, or None.
        :param start_run: Whether the run starts now, or the reply stays queued
            without one.
        :param queue_on_run_limit: Whether a reply the workspace's run limit holds
            back is queued instead of failed, when raising isn't asked.
        :raises ChatRunLimitReached: When the limit is reached and raising is asked.
        :return: The conversation, the new message, its reply and the run writing
            it, or no run when the reply is queued or failed.
        """

        message = AgentMessage.objects.create(
            conversation=conversation,
            uuid=uuid or uuid4(),
            role=role,
            sender=sender,
            unattended=role in UNATTENDED_ROLES,
            content=content,
        )
        reply = AgentMessage.objects.create(
            conversation=conversation,
            uuid=uuid4(),
            role=AgentMessage.Role.ASSISTANT,
            sender=sender,
            unattended=role in UNATTENDED_ROLES,
            content="",
            status=AgentReplyStatus.RUNNING if start_run else AgentReplyStatus.QUEUED,
        )
        run_id = None
        if failure is None and start_run:
            try:
                run_id = self._start_reply_run(conversation, reply).id
            except ChatRunLimitReached:
                if raise_on_run_limit:
                    raise
                if queue_on_run_limit:
                    reply.status = AgentReplyStatus.QUEUED
                    reply.save(update_fields=["status", "updated_on"])
                else:
                    failure = AGENT_RUN_LIMIT_REACHED
        if failure is not None:
            reply = self.finish_reply(reply.id, ChatRunStatus.FAILED, failure, None)
        return AgentMessageCreated(
            conversation,
            message,
            reply,
            run_id=run_id,
            conversation_run_id=run_id,
            created=True,
        )

    def _start_reply_run(
        self,
        conversation: AgentConversation,
        reply: AgentMessage,
        approver: AbstractUser | None = None,
    ) -> ChatRun:
        """
        Start the run writing the reply: as the person whose decision resumes it,
        else as the person it answers, or with nobody for an unattended reply. A
        test always runs as its owner.

        :param conversation: The conversation, with its agent.
        :param reply: The empty reply the run writes, with its sender.
        :param approver: The person whose decision resumes the reply, if any.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The run.
        """

        context = {"reply_id": reply.id}
        actor = reply.sender
        if approver is not None:
            context["approver_id"] = approver.id
            actor = None if reply.unattended else approver
        if conversation.is_test:
            actor = conversation.owner_user
        return ChatRunHandler().start_run(
            AGENT_RUN_TYPE,
            conversation.id,
            conversation.agent.workspace,
            actor,
            context=context,
            created_event_data={},
        )

    def _start_existing_reply(
        self, reply: AgentMessage, approver: AbstractUser | None = None
    ) -> ChatRun:
        """
        Mark a saved reply running and start the run writing it, as its
        conversation's latest activity.

        :param reply: The reply, with its conversation, agent and workspace.
        :param approver: The person whose decision resumes the reply, if any.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The run writing the reply.
        """

        conversation = reply.conversation
        conversation.save(update_fields=["updated_on"])
        reply.status = AgentReplyStatus.RUNNING
        reply.save(update_fields=["status", "updated_on"])
        return self._start_reply_run(conversation, reply, approver)

    def start_queued_replies(self, trigger: AgentTrigger) -> list[AgentMessage]:
        """
        Start the trigger's queued replies, oldest first, while fewer of its
        replies are going than its overlap rule allows, unless the trigger is
        switched off, or it, its agent or its workspace is trashed. The trigger's
        row is locked without waiting, so two callers never overfill it; one that
        finds it locked starts nothing, and the next hand-off or the sweep moves
        the queue on. Replies held back by the workspace's run limit stay queued
        for the next hand-off or sweep.

        :param trigger: The trigger whose queue moves on.
        :return: The replies now running, with their conversations, oldest first.
        """

        trigger_handler = AgentTriggerHandler()
        started = []
        with transaction.atomic():
            # No key: a firing's foreign key check takes key share on the trigger.
            locked = (
                trigger_handler.get_startable_triggers()
                .select_for_update(of=("self",), skip_locked=True, no_key=True)
                .filter(id=trigger.id)
                .only("id", "on_overlap")
                .first()
            )
            if locked is None:
                return started
            room = get_overlap_limits(locked.on_overlap).room_to_go(
                trigger_handler.count_going_replies(trigger)
            )
            # The lock re-checks the filter against a conversation trashed meanwhile.
            replies = (
                trigger_handler.get_queued_replies(trigger)
                .select_related("conversation__agent__workspace")
                .select_for_update(of=("self", "conversation"), no_key=True)[:room]
            )
            for reply in replies:
                try:
                    with transaction.atomic():
                        self._start_existing_reply(reply)
                except ChatRunLimitReached:
                    break
                started.append(reply)
        return started

    def get_waiting_reply(self, conversation: AgentConversation) -> AgentMessage | None:
        """
        Return the conversation's latest reply if it waits for decisions on its
        held calls.

        :param conversation: The conversation to look at.
        :return: The waiting reply, with its conversation, or None.
        """

        reply = conversation.messages.filter(role=AgentMessage.Role.ASSISTANT).first()
        if reply is None or reply.status != AgentReplyStatus.WAITING:
            return None
        return reply

    def _pending_approvals(self) -> QuerySet[AgentToolApproval]:
        """
        :return: The held calls waiting for a decision.
        """

        return AgentToolApproval.objects.filter(status=AgentToolApproval.Status.PENDING)

    def list_pending_replies(
        self, conversations: QuerySet[AgentConversation]
    ) -> QuerySet[AgentMessage]:
        """Load pending approvals and their steps for the given conversations."""

        pending = self._pending_approvals()
        return (
            AgentMessage.objects.filter(
                Exists(pending.filter(reply_id=OuterRef("pk"))),
                conversation__in=conversations,
            )
            .only("uuid", "steps", "conversation")
            .select_related(
                "conversation__trigger__service", "conversation__owner_user"
            )
            .prefetch_related(
                "conversation__participants",
                Prefetch("approvals", queryset=pending, to_attr="pending_approvals"),
            )
        )

    def get_conversation_pending_approval_counts(
        self, conversation_ids: list[int]
    ) -> dict[int, int]:
        """
        :param conversation_ids: The ids of the conversations to count in.
        :return: The number of held calls waiting for the owner's decision by
            conversation id, leaving out conversations with none.
        """

        return dict(
            self._pending_approvals()
            .filter(reply__conversation_id__in=conversation_ids)
            .values("reply__conversation_id")
            .annotate(count=Count("id"))
            .values_list("reply__conversation_id", "count")
        )

    def conversation_has_pending_approvals(self, conversation_id: int) -> bool:
        """
        Check whether a conversation contributes to its owner's pending count.

        :param conversation_id: The conversation, including one being restored.
        :return: Whether any of its tool calls still needs a decision.
        """

        return (
            self._pending_approvals()
            .filter(reply__conversation_id=conversation_id)
            .exists()
        )

    def get_pending_approval_counts(
        self, user_ids: list[int], agent_ids: list[int]
    ) -> dict[int, dict[int, int]]:
        """
        Count the held calls waiting for each user's decision in the untrashed
        private conversations they take part in with each Agent.

        :param user_ids: The ids of the participants to count for.
        :param agent_ids: The ids of the Agents to count in.
        :return: The number of pending approvals by Agent id, by user id, leaving
            out users and Agents with none.
        """

        counts: dict[int, dict[int, int]] = defaultdict(dict)
        for user_id, agent_id, count in (
            self._pending_approvals()
            .filter(
                reply__conversation__participants__id__in=user_ids,
                reply__conversation__shared=False,
                reply__conversation__agent_id__in=agent_ids,
                reply__conversation__trashed=False,
            )
            .values(
                "reply__conversation__participants__id", "reply__conversation__agent_id"
            )
            .annotate(count=Count("id"))
            .values_list(
                "reply__conversation__participants__id",
                "reply__conversation__agent_id",
                "count",
            )
        ):
            counts[user_id][agent_id] = count
        return dict(counts)

    def get_shared_pending_approval_counts(
        self, agent_ids: list[int]
    ) -> dict[int, int]:
        """
        Count the held calls waiting for a decision in the untrashed shared
        conversations of each Agent.

        :param agent_ids: The ids of the Agents to count in.
        :return: The number of pending approvals by Agent id, leaving out Agents
            with none.
        """

        return dict(
            self._pending_approvals()
            .filter(
                reply__conversation__shared=True,
                reply__conversation__agent_id__in=agent_ids,
                reply__conversation__trashed=False,
            )
            .values("reply__conversation__agent_id")
            .annotate(count=Count("id"))
            .values_list("reply__conversation__agent_id", "count")
        )

    def decide_approvals(
        self,
        conversation: AgentConversation,
        user: AbstractUser,
        decisions: list[AgentToolDecision],
    ) -> tuple[AgentMessage, list[AgentToolApproval], bool]:
        """
        Save the user's decisions on held calls of the conversation's waiting reply.

        :param conversation: The conversation, locked so its reply can't change.
        :param user: The user deciding.
        :param decisions: Whether each held call may run, by approval id, with the
            reason for a rejection or the answer to a question.
        :raises AgentToolApprovalNotPending: When an approval is decided already or
            isn't held by the reply waiting in the conversation.
        :raises AgentToolDecisionInvalid: When a question is answered without an
            answer or dismissed with a reason, or another call is decided with an
            answer.
        :return: The reply with its approvals, the approvals just decided, and
            whether all of them are decided.
        """

        reply = self.get_waiting_reply(conversation)
        if reply is None:
            raise AgentToolApprovalNotPending
        pending = {
            approval.id: approval
            for approval in AgentToolApproval.objects.select_for_update().filter(
                reply=reply, status=AgentToolApproval.Status.PENDING
            )
        }
        if not {decision["id"] for decision in decisions} <= pending.keys():
            raise AgentToolApprovalNotPending
        decided_on = timezone.now()
        decided = []
        for decision in decisions:
            approval = pending.pop(decision["id"])
            approval.answer = self._validate_approval_answer(approval, decision)
            approval.status = (
                AgentToolApproval.Status.APPROVED
                if decision["approved"]
                else AgentToolApproval.Status.REJECTED
            )
            approval.reason = decision.get("reason", "")
            approval.decided_by = user
            approval.decided_on = decided_on
            decided.append(approval)
        AgentToolApproval.objects.bulk_update(
            decided, ["status", "reason", "answer", "decided_by", "decided_on"]
        )
        prefetch_related_objects([reply], "approvals")
        return reply, decided, not pending

    def _validate_approval_answer(
        self, approval: AgentToolApproval, decision: AgentToolDecision
    ) -> str:
        """
        :param approval: The pending approval the decision decides.
        :param decision: The decision.
        :raises AgentToolDecisionInvalid: When the answer doesn't fit the held call.
        :return: The trimmed answer, or an empty string when no answer applies.
        """

        answer = decision.get("answer", "").strip()
        if "answer" in decision and (
            not approval.is_question or not decision["approved"]
        ):
            raise AgentToolDecisionInvalid
        if approval.is_question and (
            "reason" in decision or (decision["approved"] and not answer)
        ):
            raise AgentToolDecisionInvalid
        return answer

    def resume_reply(self, reply: AgentMessage, approver: AbstractUser) -> ChatRun:
        """
        Start the run continuing a reply whose held calls are all decided.

        Call it in the transaction that saved the last decision, so a refused run
        leaves the decisions pending.

        :param reply: The waiting reply, with its conversation and agent.
        :param approver: The person whose decision completed the held calls.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The run continuing the reply.
        """

        return self._start_existing_reply(reply, approver)

    def get_active_reply_runs(self, conversation: AgentConversation) -> dict[int, UUID]:
        """
        Return the run still writing a reply of the conversation, if any.

        :param conversation: The conversation to look at.
        :return: The id of the active run by the id of the reply it writes, empty
            when the agent isn't replying.
        """

        run = ChatRunHandler().get_active_run(AGENT_RUN_TYPE, conversation.id)
        return {run.context["reply_id"]: run.id} if run else {}

    def get_conversation_runs(self, conversation_ids: list[int]) -> dict[int, UUID]:
        """
        Return the runs writing a reply in the given conversations.

        :param conversation_ids: The ids of the conversations to look at.
        :return: The id of the active run by the id of its conversation, only for
            the conversations where the agent is replying.
        """

        return dict(
            ChatRunHandler()
            .runs.filter(
                run_type=AGENT_RUN_TYPE,
                chat_id__in=conversation_ids,
                status__in=ACTIVE_CHAT_RUN_STATUSES,
            )
            .values_list("chat_id", "id")
        )

    @staticmethod
    def _latest_reply_status() -> Coalesce:
        """
        :return: The status of the latest reply in the outer conversation, empty
            without a reply so a negated filter keeps the conversation.
        """

        latest = (
            AgentMessage.objects.filter(
                conversation_id=OuterRef("pk"), role=AgentMessage.Role.ASSISTANT
            )
            .order_by("-id")
            .values("status")[:1]
        )
        return Coalesce(Subquery(latest), Value(""))

    def get_failed_conversation_ids(self, conversation_ids: list[int]) -> set[int]:
        """
        :param conversation_ids: The ids of the conversations to look at.
        :return: The ids of those whose latest reply failed.
        """

        return set(
            AgentConversation.objects.filter(id__in=conversation_ids)
            .annotate(latest_reply_status=self._latest_reply_status())
            .filter(latest_reply_status=AgentReplyStatus.FAILED)
            .values_list("id", flat=True)
        )

    def get_accessible_conversations(
        self, user: AbstractUser
    ) -> QuerySet[AgentConversation]:
        """
        Return the user's own and the shared conversations in untrashed Agents and
        workspaces, while the user is still a member of the workspace.

        :param user: The user reading the conversations.
        :return: The conversations.
        """

        return AgentConversation.objects.filter(
            self._visible_to(user),
            agent__trashed=False,
            agent__workspace__trashed=False,
            agent__workspace__workspaceuser__user_id=user.id,
        )

    def get_reply(self, reply_id: int) -> AgentMessage:
        """
        Fetch a reply with the person it answers, its conversation, the
        conversation's trigger or channel and its agent.

        :param reply_id: The id of the reply.
        :raises AgentConversationDoesNotExist: When the reply no longer exists or its
            conversation is in the trash.
        :return: The reply.
        """

        reply = (
            AgentMessage.objects.select_related(
                "conversation__agent__workspace",
                "sender__profile",
                "conversation__trigger",
                "conversation__channel",
            )
            .filter(id=reply_id, conversation__trashed=False)
            .first()
        )
        if reply is None:
            raise AgentConversationDoesNotExist
        return reply

    def get_action_tools(self, agent: AgentApplication) -> list[BoundActionTool]:
        """
        Bind the Agent's enabled actions that are ready to run. Each acts through
        its own service, as the Agent's workspace identity for a type that acts as
        it.

        :param agent: The Agent.
        :return: One tool per callable action.
        """

        return [
            BoundActionTool.from_action(action)
            for action in AgentActionHandler().get_callable_actions(agent)
        ]

    def get_reply_request(self, reply: AgentMessage) -> AgentReplyRequest:
        """
        Collect what the model needs to write a reply, or to continue it once the
        owner decided the calls its paused run held.

        :param reply: The reply, with its conversation and agent.
        :return: The instructions, the model and the tools, with the prompt and the
            earlier messages, or with the paused run and the owner's decisions.
        """

        conversation = reply.conversation
        agent = conversation.agent
        trigger = conversation.trigger if reply.unattended else None
        run_as = self.resolve_run_as_subject(
            agent.run_as_subject_type, agent.run_as_subject_id, agent.workspace
        )
        transcript = self._get_paused_transcript(reply)
        acting_subject = (
            run_as.subject
            if run_as.status == AgentRunAsState.ACTIVE
            and (
                transcript is None
                or transcript.paused_as(run_as.subject_type, run_as.subject_id)
            )
            else None
        )
        # A generation keeps its selected identity and tools until it ends or is
        # stopped. Configuration edits apply when the next generation is prepared.
        deactivated = (
            self.get_deactivated_tools(agent.workspace) if acting_subject else []
        )
        tools: AgentToolConfiguration = (
            self.get_tool_configuration(agent, deactivated)
            if acting_subject
            else {"allowed_tools": [], "ask_first_tools": []}
        )
        mcp_servers = self.get_mcp_servers(agent)
        all_action_tools = self.get_action_tools(agent)
        identity_action_names = {
            tool.type
            for tool in all_action_tools
            if tool.action_type.acts_as_run_identity
        }
        # Like the workspace tools, an action that acts as the identity can't act
        # for a run held as another one.
        action_tools = [
            tool
            for tool in all_action_tools
            if acting_subject is not None or tool.type not in identity_action_names
        ]
        may_ask_person = trigger is not None and trigger.may_ask_person
        # Like search, a resumed run opens pages only if it could before it paused.
        web_fetch_enabled = agent.web_fetch_enabled and (
            transcript is None or transcript.paused_web_fetch
        )
        resume = (
            None
            if transcript is None
            else self._get_reply_resume(
                reply,
                ConversationTypeAdapter.validate_python(transcript.paused_conversation),
                {
                    **{name: "" for name in tools["allowed_tools"]},
                    **{
                        name: tool.approval_key
                        for server in mcp_servers
                        for name, tool in server.model_tool_names().items()
                    },
                    **{tool.type: tool.approval_key for tool in action_tools},
                    **({WEB_FETCH_TOOL_NAME: ""} if web_fetch_enabled else {}),
                },
                DISALLOWED_TOOL_CALL_NOTE
                if acting_subject
                else RUN_AS_LOST_TOOL_CALL_NOTE,
                identity_action_names,
            )
        )
        prompt, history = (
            (None, []) if resume is not None else self._get_reply_prompt(reply)
        )
        web_search_tool = (
            self._get_web_search_tool(
                agent,
                bool(tools["allowed_tools"])
                or bool(mcp_servers)
                or bool(action_tools)
                or web_fetch_enabled
                or may_ask_person,
            )
            if agent.web_search_enabled
            and (transcript is None or transcript.paused_web_search)
            else None
        )
        return AgentReplyRequest(
            reply_id=reply.id,
            workspace=agent.workspace,
            instructions=agent.instructions,
            unavailable_tool_messages=self._get_unavailable_tool_messages(
                agent, deactivated
            ),
            provider_type=agent.provider_type,
            model_identifier=agent.model_identifier,
            prompt=prompt,
            history=history,
            resume=resume,
            run_as_unavailable=run_as.status
            in {AgentRunAsState.TRASHED, AgentRunAsState.MISSING},
            acting_subject=acting_subject,
            allowed_tool_names=tools["allowed_tools"],
            ask_first_tool_names=tools["ask_first_tools"],
            action_tools=action_tools,
            timezone=self._get_reply_timezone(reply),
            conversation_user=self._get_conversation_user(reply),
            names_senders=not reply.unattended
            and self._has_several_writers(conversation),
            mcp_servers=mcp_servers,
            reasoning_effort=agent.reasoning_effort,
            web_search_tool=web_search_tool,
            web_search_enabled=agent.web_search_enabled,
            started_by_trigger=conversation.started_by_trigger,
            started_by_channel=conversation.started_by_channel,
            unattended=reply.unattended and not conversation.started_by_channel,
            trigger_name=None if trigger is None else trigger.name or None,
            may_ask_person=may_ask_person,
            web_fetch_enabled=web_fetch_enabled,
            is_test=conversation.is_test,
        )

    def has_mcp_tools(self, agent: AgentApplication) -> bool:
        """
        Whether a reply may offer MCP tools: one of the Agent's switched-on
        servers has a tool turned on and, if it uses OAuth, an account
        connected. Unlike `get_mcp_servers` it doesn't refresh a token, so it
        suits reads.

        :param agent: The Agent.
        :return: True when a server offers a tool.
        """

        return (
            MCPServerTool.objects.filter(
                integration__application_id=agent.id,
                integration__trashed=False,
                integration__enabled=True,
                enabled=True,
                removed=False,
            )
            .exclude(
                integration__auth_type=MCPAuthType.OAUTH,
                integration__oauth_connected_at__isnull=True,
            )
            .exists()
        )

    def get_mcp_servers(self, agent: AgentApplication) -> tuple[MCPServerSnapshot, ...]:
        """
        Read the Agent's switched-on MCP servers that have tools turned on. They
        don't depend on the Agent's workspace identity: their tools act with the
        server's own credential, not in the workspace.

        :param agent: The Agent.
        :return: One snapshot per server, in the integrations' order.
        """

        enabled_tools = Prefetch(
            "tools",
            queryset=MCPServerTool.objects.filter(enabled=True, removed=False),
            to_attr="enabled_tools",
        )
        servers = MCPServerIntegration.objects.filter(
            application_id=agent.id, trashed=False, enabled=True
        ).prefetch_related(enabled_tools)
        snapshots = []
        for server in servers:
            if not server.enabled_tools:
                continue
            try:
                # Refreshes an OAuth token that expires soon, before the reply
                # starts, so the reply itself never writes to the database.
                connection = MCPServerHandler().get_connection(server)
            except MCPServerNotConnected:
                # Its tools can't be called until an editor connects again.
                continue
            snapshots.append(
                MCPServerSnapshot.from_integration(
                    server, server.enabled_tools, connection
                )
            )
        return tuple(snapshots)

    def _get_reply_timezone(self, reply: AgentMessage) -> str | None:
        """
        :param reply: The reply being written, with its sender.
        :return: The timezone the reply's tools read dates in: its sender's, or for
            a trigger's reply the trigger's, so "today" means the day the builder
            scheduled it for. None when the sender was deleted, and for a
            visitor's reply.
        """

        if not reply.unattended:
            return reply.sender.profile.timezone if reply.sender else None
        if reply.conversation.started_by_channel:
            return None
        return trigger_timezone_name(reply.conversation.trigger.service.specific)

    def _get_unavailable_tool_messages(
        self, agent: AgentApplication, deactivated: list[str]
    ) -> list[str]:
        """
        :param agent: The Agent to read.
        :param deactivated: The tools its workspace can't use, in registry order.
        :return: One instruction per reason, naming the tools the Agent was
            allowed and its workspace can't use.
        """

        if not deactivated:
            return []
        lost = set(
            agent.allowed_tools.filter(name__in=deactivated).values_list(
                "name", flat=True
            )
        )
        names_by_reason: dict[str, list[str]] = defaultdict(list)
        for name in deactivated:
            reason = agent_tool_type_registry.get(name).unavailable_reason
            if name in lost and reason:
                names_by_reason[reason].append(name)
        return [
            DEACTIVATED_TOOLS_INSTRUCTIONS.format(reason=reason, tools=", ".join(names))
            for reason, names in names_by_reason.items()
        ]

    def _has_several_writers(self, conversation: AgentConversation) -> bool:
        """
        :param conversation: The conversation a reply is written in.
        :return: Whether more than one person can write in it: everyone reading a
            shared one, or the people its owner asked to approve in a private one.
        """

        return (
            conversation.shared
            or conversation.participants.exclude(id=conversation.owner_user_id).exists()
        )

    def _get_conversation_user(
        self, reply: AgentMessage
    ) -> AgentConversationUser | None:
        """
        :param reply: The reply being written, with its sender.
        :return: The person it answers, named on one short line as the name ends
            up in the instructions, or None for an unattended reply or a deleted
            sender, whose reply someone they asked to approve may resume.
        """

        if reply.unattended or reply.sender is None:
            return None
        return AgentConversationUser.of(reply.sender)

    def _get_paused_transcript(
        self, reply: AgentMessage
    ) -> AgentReplyTranscript | None:
        """
        :param reply: The reply.
        :return: Its transcript with the paused run, without the model messages, or
            None when the reply isn't paused.
        """

        return (
            AgentReplyTranscript.objects.filter(
                reply=reply, paused_conversation__isnull=False
            )
            .only(
                "paused_conversation",
                "paused_web_search",
                "paused_web_fetch",
                "paused_run_as_subject_type",
                "paused_run_as_subject_id",
            )
            .first()
        )

    def _get_reply_prompt(
        self, reply: AgentMessage
    ) -> tuple[AgentMessage, list[AgentMessage]]:
        """
        Find what a reply answers: the message right before it.

        :param reply: The reply.
        :return: The prompt and the recent messages before it, oldest first, each
            with its sender and the decided questions that are replayed.
        """

        questions = (
            AgentToolApproval.objects.filter(tool_name=ASK_PERSON_TOOL_NAME)
            .exclude(status=AgentToolApproval.Status.PENDING)
            .select_related("decided_by")
            .order_by("pause", "id")
        )
        prompt, *history = (
            reply.conversation.messages.filter(id__lt=reply.id)
            .select_related("sender")
            .order_by("-id")
            .prefetch_related(
                Prefetch("approvals", queryset=questions, to_attr="decided_questions")
            )[: HISTORY_MESSAGE_LIMIT + 1]
        )
        return prompt, history[::-1]

    def _get_reply_resume(
        self,
        reply: AgentMessage,
        paused_conversation: Conversation,
        callable_tools: dict[str, str],
        disallowed_note: str,
        identity_action_names: set[str],
    ) -> AgentReplyResume:
        """
        Continue a paused reply with the owner's decision on each held call, showing
        its saved steps again and updating those of the held calls in place.

        :param reply: The paused reply.
        :param paused_conversation: Its paused run, holding the calls.
        :param callable_tools: The tools the reply may call now, with the
            approval key of the MCP ones and the actions.
        :param disallowed_note: Tells the model why an approved call can't run.
        :param identity_action_names: The actions that act as the Agent's
            identity, like the workspace tools.
        :return: The paused run with the decisions, the answers to its questions
            and the saved steps.
        """

        held = paused_conversation.deferred_tool_requests
        held_ids = {call.tool_call_id for call in [*held.approvals, *held.calls]}
        # Providers may reuse a call id in a later response, so the newest row holds it.
        approvals = {
            approval.tool_call_id: approval
            for approval in reply.approvals.all()
            if approval.tool_call_id in held_ids
        }
        # An undecided call gets no result, so the run fails instead of guessing.
        decided = {
            tool_call_id: approval
            for tool_call_id, approval in approvals.items()
            if approval.status != AgentToolApproval.Status.PENDING
        }
        return AgentReplyResume(
            paused_conversation=paused_conversation,
            deferred_tool_results=held.build_results(
                approvals={
                    tool_call_id: self._get_approval_result(
                        approval, callable_tools, disallowed_note, identity_action_names
                    )
                    for tool_call_id, approval in decided.items()
                    if not approval.is_question
                },
                calls={
                    tool_call_id: approval.answer
                    if approval.status == AgentToolApproval.Status.APPROVED
                    else ASK_PERSON_DISMISSED_NOTE
                    for tool_call_id, approval in decided.items()
                    if approval.is_question
                },
                # A held action call sends the values kept when it was held.
                metadata=held.metadata,
            ),
            saved_steps=reply.steps or [],
            held_step_ids={
                tool_call_id: approval.step_id
                for tool_call_id, approval in approvals.items()
            },
            approved_ids=frozenset(
                tool_call_id
                for tool_call_id, approval in approvals.items()
                if approval.status == AgentToolApproval.Status.APPROVED
            ),
        )

    def _get_approval_result(
        self,
        approval: AgentToolApproval,
        callable_tools: dict[str, str],
        disallowed_note: str,
        identity_action_names: set[str],
    ) -> ToolApproved | ToolDenied:
        """
        Tell the model what the owner decided about a held call. An approved call
        to a tool the reply may no longer call, or to an MCP tool or action that
        changed since it was held, is denied instead, and its step then shows a
        permission failure rather than a rejection.

        :param approval: The decided approval of the call.
        :param callable_tools: The tools the reply may call now, with the
            approval key of the MCP ones and the actions.
        :param disallowed_note: Tells the model why an approved call can't run.
        :param identity_action_names: The actions that act as the Agent's
            identity, like the workspace tools.
        :return: Whether the call runs, or why it doesn't.
        """

        if approval.status == AgentToolApproval.Status.REJECTED:
            return ToolDenied(
                f"{REJECTED_TOOL_CALL_NOTE} Their reason: {approval.reason}"
                if approval.reason
                else REJECTED_TOOL_CALL_NOTE
            )
        if approval.tool_name not in callable_tools:
            # These don't act as the Agent's identity, so losing it isn't why.
            return ToolDenied(
                DISALLOWED_TOOL_CALL_NOTE
                if approval.tool_name == WEB_FETCH_TOOL_NAME
                or (
                    approval.tool_key
                    and approval.tool_name not in identity_action_names
                )
                else disallowed_note
            )
        if callable_tools[approval.tool_name] != approval.tool_key:
            return ToolDenied(TOOL_CHANGED_CALL_NOTE)
        return ToolApproved()

    def finish_reply(
        self,
        reply_id: int,
        status: str,
        error_code: str,
        result: AgentReplyResult | None,
    ) -> AgentMessage | None:
        """
        Save how a run of a reply ended, with its text, activity and, when the
        responder reports the model it used, its transcript, unless the reply no
        longer exists. A paused run leaves the reply waiting for the owner's approval
        of its held calls. Characters PostgreSQL can't store are dropped from the
        text; steps come clean from ``ChatRunSteps``. Blank text, no steps and a run
        that never started keep what an earlier run of the reply saved, so a failed
        resume still shows the paused reply.

        :param reply_id: The id of the reply.
        :param status: The final status of the run: completed, cancelled or failed.
        :param error_code: Why the reply failed, or an empty string.
        :param result: What the run produced, or None when it never started.
        :return: The saved reply with its conversation, or None when it no longer
            exists.
        """

        # The caller's lock on the run or the reply serializes everything ending it.
        reply = (
            AgentMessage.objects.select_related("conversation", "stopped_by")
            .filter(id=reply_id)
            .first()
        )
        if reply is None:
            return None
        paused = result is not None and result.paused
        reply.status = AgentReplyStatus.WAITING if paused else status
        reply.error_code = error_code
        content = remove_unstorable_characters(result.text if result else "")
        if content.strip():
            reply.content = content
        steps = (
            result.steps
            if result and result.steps
            else stop_running_steps(reply.steps or [])
        )
        if not paused:
            steps = self._end_held_steps(reply, steps, resumed=result is not None)
        reply.steps = steps or None
        if result and result.tool_errors:
            reply.tool_errors = {
                **(reply.tool_errors or {}),
                **remove_unstorable_characters(result.tool_errors),
            }
        reply.save(
            update_fields=[
                "status",
                "error_code",
                "content",
                "steps",
                "tool_errors",
                "updated_on",
            ]
        )
        self._save_transcript(reply, result)
        if paused:
            last_pause = reply.approvals.aggregate(last=Max("pause"))["last"] or 0
            AgentToolApproval.objects.bulk_create(
                AgentToolApproval(
                    reply=reply,
                    tool_call_id=call.tool_call_id,
                    step_id=call.step_id,
                    pause=last_pause + 1,
                    tool_name=call.tool_name,
                    tool_key=result.tool_keys.get(call.tool_name, ""),
                    held_by_test=call.tool_call_id in result.held_by_test,
                )
                for call in result.waiting_calls
            )
        reply.conversation.save(update_fields=["updated_on"])
        agent_reply_finished.send(self, reply=reply)
        return reply

    def _end_held_steps(
        self, reply: AgentMessage, steps: list[ChatRunStep], resumed: bool
    ) -> list[ChatRunStep]:
        """
        End the held calls of a reply that ends without resuming them, by the
        owner's decision on each.

        :param reply: The reply.
        :param steps: Its steps.
        :param resumed: Whether the reply resumed, so its approved calls may have
            run.
        :return: The steps with none left waiting.
        """

        if not any(step["status"] == ChatRunStepStatus.WAITING for step in steps):
            return steps
        decisions = {
            approval.step_id: approval.status for approval in reply.approvals.all()
        }
        return end_waiting_steps(
            steps,
            rejected_step_ids={
                step_id
                for step_id, status in decisions.items()
                if status == AgentToolApproval.Status.REJECTED
            },
            approved_step_ids={
                step_id
                for step_id, status in decisions.items()
                if resumed and status == AgentToolApproval.Status.APPROVED
            },
        )

    def _save_transcript(
        self, reply: AgentMessage, result: AgentReplyResult | None
    ) -> None:
        """
        Add a run's model messages to the reply's transcript and keep the paused
        run only while the reply waits. A run without a model result keeps the
        transcript of earlier runs.

        :param reply: The reply the run wrote.
        :param result: What the run produced, or None when it never started.
        """

        if result is None or not result.provider_type:
            AgentReplyTranscript.objects.filter(reply=reply).update(
                **self._paused_fields(None)
            )
            return
        transcript = AgentReplyTranscript.objects.filter(reply=reply).first()
        if transcript is None:
            transcript = AgentReplyTranscript(
                reply=reply,
                provider_type=result.provider_type,
                model_identifier=result.model_identifier,
            )
        for name, value in self._paused_fields(result.paused_run).items():
            setattr(transcript, name, value)
        if result.model_messages is not None:
            transcript.provider_type = result.provider_type
            transcript.model_identifier = result.model_identifier
            # Each run of a paused reply adds only its new messages.
            transcript.model_messages = [
                *(transcript.model_messages or []),
                *remove_unstorable_characters(result.model_messages),
            ]
            transcript.usage = result.usage
        transcript.save()

    def _paused_fields(self, paused_run: AgentPausedRun | None) -> dict[str, Any]:
        """
        :param paused_run: The run that paused, or None when the reply isn't paused.
        :return: The transcript's paused run fields, cleared when there is none.
        """

        if paused_run is None:
            return {
                "paused_conversation": None,
                "paused_web_search": False,
                "paused_web_fetch": False,
                "paused_run_as_subject_type": None,
                "paused_run_as_subject_id": None,
            }
        run_as = paused_run.run_as
        return {
            "paused_conversation": remove_unstorable_characters(
                paused_run.conversation
            ),
            "paused_web_search": paused_run.web_search,
            "paused_web_fetch": paused_run.web_fetch,
            "paused_run_as_subject_type": None
            if run_as is None
            else subject_type_registry.get_by_model(run_as).type,
            "paused_run_as_subject_id": None if run_as is None else run_as.pk,
        }

    def refresh_unfinished_replies(
        self, messages: list[AgentMessage], active_runs: dict[int, UUID]
    ) -> list[AgentMessage]:
        """
        Read again, from the primary database, the replies that still look
        unfinished although no run writes them any more: the messages were read
        before the runs, maybe from a lagging replica.

        :param messages: Messages, possibly read from a replica.
        :param active_runs: The active run by reply id, read after the messages.
        :return: The same messages, with the replies whose run ended read again.
        """

        ended = [
            message.id
            for message in messages
            if message.status in ACTIVE_CHAT_RUN_STATUSES
            and message.id not in active_runs
        ]
        if not ended:
            return messages
        fresh = (
            AgentMessage.objects.using(DEFAULT_DB_ALIAS)
            .prefetch_related(
                Prefetch(
                    "approvals",
                    queryset=AgentToolApproval.objects.using(DEFAULT_DB_ALIAS),
                )
            )
            .in_bulk(ended)
        )
        return [fresh.get(message.id, message) for message in messages]

    def mark_reply_interrupted(self, reply_id: int) -> AgentConversation | None:
        """
        Show that a started reply did not complete, unless it already ended, the
        way a run ending without a model result does.

        :param reply_id: The id of the reply.
        :return: The reply's conversation when this ended the reply, else None.
        """

        still_active = (
            AgentMessage.objects.select_for_update()
            .filter(id=reply_id, status__in=ACTIVE_CHAT_RUN_STATUSES)
            .exists()
        )
        if not still_active:
            return None
        reply = self.finish_reply(
            reply_id,
            ChatRunStatus.FAILED,
            ChatRunErrorCode.INTERRUPTED,
            AgentReplyResult(text=""),
        )
        return reply.conversation

    def export_conversations(
        self, agent: AgentApplication, as_examples: bool = False
    ) -> list[dict]:
        """
        Serialize the agent's conversations and messages: all of them for an internal
        copy, or only the examples for any other export. Reply transcripts stay
        behind: they hold every tool result, and nothing reads them.

        :param agent: The agent whose conversations are exported.
        :param as_examples: Export them as the examples an export or a template
            carries: only the shared, pinned ones a member started, so that
            sharing and pinning a conversation is what picks it, without the people
            who own them or sent their messages, and without the tool steps of the
            replies, which hold the inputs and results of the calls and the ids of
            the author's tables.
        :return: The conversations, oldest first, each with its messages in the order
            they were sent.
        """

        conversations = AgentConversation.objects.filter(agent=agent)
        if as_examples:
            # Never a private conversation, which whoever exports may not even
            # see, a visitor's, one a trigger started, nor a test of the Agent.
            conversations = conversations.filter(
                shared=True,
                pinned=True,
                started_by_trigger=False,
                started_by_channel=False,
                is_test=False,
            )
        messages = AgentMessage.objects.order_by("id")
        # Examples leave out the steps, and the approvals are only read to end them.
        messages = (
            messages.defer("steps")
            if as_examples
            else messages.prefetch_related("approvals")
        )
        conversations = conversations.order_by("id").prefetch_related(
            *([] if as_examples else ["participants"]),
            Prefetch("messages", queryset=messages),
        )
        return [
            {
                "title": conversation.title,
                "pinned": conversation.pinned,
                "is_test": conversation.is_test,
                "owner_user_id": None if as_examples else conversation.owner_user_id,
                "shared": conversation.shared,
                "started_by_trigger": conversation.started_by_trigger,
                "is_example": as_examples or conversation.is_example,
                "started_by_channel": conversation.started_by_channel,
                "participant_ids": []
                if as_examples
                else [user.id for user in conversation.participants.all()],
                "trigger_id": conversation.trigger_id,
                "channel_id": conversation.channel_id,
                "created_on": conversation.created_on.isoformat(),
                "updated_on": conversation.updated_on.isoformat(),
                "messages": [
                    {
                        "role": message.role,
                        "sender_id": None if as_examples else message.sender_id,
                        "unattended": message.unattended,
                        "content": message.content,
                        "status": message.status,
                        "error_code": message.error_code,
                        # Approvals aren't copied, so the copy gets held calls ended.
                        "steps": None
                        if as_examples
                        else self._end_held_steps(
                            message,
                            message.steps or [],
                            resumed=message.status != AgentReplyStatus.WAITING,
                        )
                        or None,
                        "created_on": message.created_on.isoformat(),
                        "updated_on": message.updated_on.isoformat(),
                    }
                    for message in conversation.messages.all()
                ],
            }
            for conversation in conversations
        ]

    def import_conversations(
        self,
        agent: AgentApplication,
        serialized_conversations: list[dict],
        id_mapping: dict,
        as_examples: bool = False,
    ) -> None:
        """
        Copy conversations with their messages into the agent with new uuids.
        Private conversations whose participants were all deleted are skipped,
        others are kept without the users deleted since, and a reply still being
        written or waiting for approvals is ended as interrupted. A conversation
        whose trigger or channel wasn't copied loses the link, as it does when the
        trigger or channel is deleted.

        :param agent: The agent to copy the conversations into.
        :param serialized_conversations: The conversations from export_conversations.
        :param id_mapping: The export-to-import id map, with the ``agent_triggers``
            and ``agent_channels`` the agent's triggers and channels were imported
            under.
        :param as_examples: Import them as examples: only those the export picks
            as such, never attributed to a user of this instance and without tool
            steps, whatever the file says. The users, steps and timestamps can be
            left out of the file.
        """

        def participant_ids(data: dict) -> list[int]:
            # The examples of a template take part in nothing here.
            return [] if as_examples else data["participant_ids"]

        existing_user_ids = set()
        if not as_examples:
            referenced_user_ids = {
                user_id
                for data in serialized_conversations
                for user_id in (
                    data["owner_user_id"],
                    *participant_ids(data),
                    *(message["sender_id"] for message in data["messages"]),
                )
                if user_id is not None
            }
            existing_user_ids = set(
                get_user_model()
                .objects.filter(id__in=referenced_user_ids)
                .values_list("id", flat=True)
            )

        def existing(data: dict, key: str) -> int | None:
            if as_examples:
                return None
            user_id = data[key]
            return user_id if user_id in existing_user_ids else None

        def parsed_time(value) -> datetime | None:
            try:
                return parse_datetime(value) if isinstance(value, str) else None
            except ValueError:
                return None

        def restore_timestamps(instance, data: dict) -> None:
            # An example without them keeps the time it was imported.
            for key in ("created_on", "updated_on"):
                if not as_examples:
                    setattr(instance, key, parse_datetime(data[key]))
                elif value := parsed_time(data.get(key)):
                    setattr(instance, key, value)

        def is_well_formed_message(message) -> bool:
            return (
                isinstance(message, dict)
                and message.get("role") in AgentMessage.Role.values
                and isinstance(message.get("content"), str)
                and message.get("status") in (None, *AgentReplyStatus.values)
                and isinstance(message.get("error_code") or "", str)
            )

        def is_example(data: dict) -> bool:
            # The same rule as the export, also for a file written by hand, which
            # skips an example it can't read instead of failing the whole import.
            return (
                isinstance(data, dict)
                and data.get("shared", False) is True
                and data.get("pinned", False) is True
                and not data.get("started_by_trigger", False)
                and not data.get("started_by_channel", False)
                and not data.get("is_test", False)
                and isinstance(data.get("title"), str)
                and isinstance(data.get("messages"), list)
                and all(is_well_formed_message(m) for m in data["messages"])
            )

        def is_retained(data: dict) -> bool:
            if as_examples:
                return is_example(data)
            return data["shared"] or bool(
                existing_user_ids.intersection(participant_ids(data))
            )

        retained_data = [data for data in serialized_conversations if is_retained(data)]
        trigger_ids = id_mapping.get("agent_triggers", {})
        channel_ids = id_mapping.get("agent_channels", {})
        conversations = [
            AgentConversation(
                agent=agent,
                uuid=uuid4(),
                title=data["title"][:250],
                pinned=data.get("pinned", False),
                is_test=data.get("is_test", False),
                owner_user_id=existing(data, "owner_user_id"),
                shared=data["shared"],
                started_by_trigger=data.get("started_by_trigger", False),
                is_example=as_examples or data.get("is_example", False),
                started_by_channel=data.get("started_by_channel", False),
                trigger_id=trigger_ids.get(data.get("trigger_id")),
                channel_id=channel_ids.get(data.get("channel_id")),
            )
            for data in retained_data
        ]

        AgentConversation.objects.bulk_create(conversations, batch_size=1000)
        messages = []
        message_data = []
        Participant = AgentConversation.participants.through
        Participant.objects.bulk_create(
            [
                Participant(agentconversation_id=conversation.id, user_id=user_id)
                for conversation, data in zip(conversations, retained_data)
                for user_id in existing_user_ids.intersection(participant_ids(data))
            ],
            batch_size=1000,
        )
        for conversation, data in zip(conversations, retained_data):
            restore_timestamps(conversation, data)
            for serialized_message in data["messages"]:
                status = serialized_message.get("status")
                error_code = serialized_message.get("error_code") or ""
                # Approvals are not copied, so a waiting reply could never resume.
                if (
                    status in ACTIVE_CHAT_RUN_STATUSES
                    or status == AgentReplyStatus.WAITING
                ):
                    status = ChatRunStatus.FAILED
                    error_code = ChatRunErrorCode.INTERRUPTED
                messages.append(
                    AgentMessage(
                        conversation=conversation,
                        uuid=uuid4(),
                        role=serialized_message["role"],
                        sender_id=existing(serialized_message, "sender_id"),
                        unattended=serialized_message.get("unattended", False),
                        content=serialized_message["content"],
                        status=status,
                        error_code=error_code,
                        steps=None
                        if as_examples
                        else stop_running_steps(serialized_message.get("steps") or [])
                        or None,
                    )
                )
                message_data.append(serialized_message)

        # auto_now overrides timestamps in bulk_create, so restore the captured ones.
        AgentConversation.objects.bulk_update(
            conversations, ["created_on", "updated_on"], batch_size=1000
        )
        AgentMessage.objects.bulk_create(messages, batch_size=1000)
        for message, data in zip(messages, message_data):
            restore_timestamps(message, data)
        AgentMessage.objects.bulk_update(
            messages, ["created_on", "updated_on"], batch_size=1000
        )
