from uuid import UUID

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.mixins import UnknownFieldRaisesExceptionSerializerMixin
from baserow.api.pagination import KeysetCursorField, PageNumberPagination
from baserow.contrib.agent.constants import (
    AGENT_SUGGESTED_MESSAGE_MAX_LENGTH,
    AGENT_SUGGESTED_MESSAGES_MAX,
    ASK_PERSON_ANSWER_MAX_LENGTH,
    RUN_AS_SUBJECT_TYPES,
    AgentConfigurationErrorCode,
    AgentReadinessState,
    AgentRunAsState,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import (
    AgentApplication,
    AgentConversation,
    AgentMessage,
    AgentToolApproval,
)
from baserow.contrib.agent.registries import agent_tool_type_registry
from baserow.contrib.agent.types import AgentConfiguration, AgentConversationCursor
from baserow.contrib.agent.validators import (
    AGENT_REJECTION_REASON_MAX_LENGTH,
    AGENT_TEXT_MAX_LENGTH,
)
from baserow.core.chat_runs.constants import ChatRunStepStatus
from baserow.core.generative_ai.constants import ReasoningEffort
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.services.registries import service_type_registry
from baserow.core.tools.errors import ToolErrorCode
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.user.identity import is_identity

READINESS_CHOICES = [state.value for state in AgentReadinessState]
REASONING_EFFORT_CHOICES = [effort.value for effort in ReasoningEffort]


class AgentApplicationSerializer(serializers.ModelSerializer):
    readiness = serializers.SerializerMethodField(
        help_text="Whether the agent's configuration is complete and its model is enabled."
    )

    waits_for_identity = serializers.SerializerMethodField(
        help_text="Whether the agent came with an identity that doesn't exist yet. "
        "Installing it as a template creates the identity when the installer may."
    )

    suggested_messages = serializers.ListField(
        child=serializers.CharField(),
        help_text="The messages a new conversation suggests, in display order.",
    )

    class Meta:
        model = AgentApplication
        fields = ("name", "readiness", "waits_for_identity", "suggested_messages")

    @extend_schema_field(serializers.BooleanField())
    def get_waits_for_identity(self, instance: AgentApplication) -> bool:
        return instance.identity_definition_id is not None

    @extend_schema_field(serializers.ChoiceField(choices=READINESS_CHOICES))
    def get_readiness(self, instance: AgentApplication) -> AgentReadinessState:
        """
        Compute the readiness without exposing the configuration values.

        :param instance: The Agent being serialized.
        :return: The readiness of the Agent.
        """

        # List views pass provider states so they aren't loaded per workspace.
        provider_state = self.context.get("ai_provider_states", {}).get(
            instance.workspace_id
        )
        readiness, _ = AgentHandler().get_configuration_readiness(
            instance, provider_state=provider_state
        )
        return readiness


class AgentRunAsSerializer(serializers.Serializer):
    type = serializers.CharField(allow_null=True, required=False)
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(allow_null=True, required=False)
    trashed = serializers.BooleanField(required=False)
    can_associate = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(
        required=False,
        choices=[
            state.value for state in AgentRunAsState if state != AgentRunAsState.UNSET
        ],
    )


class AgentRunAsOptionSerializer(serializers.Serializer):
    """A selectable identity returned by the Agent's scoped run-as endpoint."""

    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class AgentOptionsQueryParamsSerializer(serializers.Serializer):
    page = serializers.IntegerField(min_value=1, required=False, default=1)
    size = serializers.IntegerField(min_value=1, max_value=100, required=False)
    search = serializers.CharField(required=False, allow_blank=True, default="")


class AgentToolSerializer(serializers.Serializer):
    name = serializers.CharField()
    group = serializers.CharField()
    changes_data = serializers.BooleanField()
    requires = serializers.ListField(
        child=serializers.CharField(),
        help_text="The tools an Agent must be allowed to be allowed this one.",
    )
    deactivated = serializers.BooleanField(
        help_text="Whether the Agent's workspace can't use the tool, for lack of a "
        "licence for example. A deactivated tool can't be allowed."
    )


class AgentConfigurationSerializer(serializers.Serializer):
    # Settings readers need readiness from the same snapshot as the editable values,
    # including after PATCH. Application payloads expose readiness to all readers.
    readiness = serializers.ChoiceField(choices=READINESS_CHOICES)
    instructions = serializers.CharField(allow_blank=True, trim_whitespace=False)
    suggested_messages = serializers.ListField(
        child=serializers.CharField(),
        help_text="The messages a new conversation suggests, in display order.",
    )
    provider_type = serializers.CharField(allow_null=True)
    model_identifier = serializers.CharField(allow_null=True)
    reasoning_effort = serializers.ChoiceField(
        choices=REASONING_EFFORT_CHOICES,
        allow_null=True,
        help_text="How much the model reasons before it replies. Null uses the "
        "model's default.",
    )
    applied_reasoning_effort = serializers.ChoiceField(
        choices=REASONING_EFFORT_CHOICES,
        allow_null=True,
        help_text="The reasoning effort replies use with the selected model: the "
        "chosen one, or the next higher one the model accepts. Null means replies "
        "use the model's default, because none is chosen, the model doesn't accept "
        "one, or the model isn't available.",
    )
    run_as = serializers.SerializerMethodField(
        help_text="The configured identity and its active, trashed or missing status. "
        "Null means no workspace access was selected."
    )
    allowed_tools = serializers.ListField(
        child=serializers.CharField(),
        help_text="The names of the tools the agent may call while it has an "
        "identity to act as.",
    )
    ask_first_tools = serializers.ListField(
        child=serializers.CharField(),
        help_text="The allowed tools that require approval before they run.",
    )
    pending_tools = serializers.ListField(
        child=serializers.CharField(),
        help_text="The tools an imported agent turns on when an identity is first "
        "selected without choosing tools.",
    )
    pending_ask_first_tools = serializers.ListField(
        child=serializers.CharField(),
        help_text="The pending tools that will require approval before they run.",
    )
    available_tools = serializers.SerializerMethodField(
        help_text="Every tool an agent can be allowed to call, with its group and "
        "whether it changes data."
    )
    web_search_enabled = serializers.BooleanField(
        help_text="Whether the agent may search the web through its AI provider."
    )
    web_search_available = serializers.BooleanField(
        help_text="Whether the agent's model may try to search the web. Its provider "
        "can still refuse a search, which the reply then shows."
    )
    web_search_blocked_by_tools = serializers.BooleanField(
        help_text="Whether the agent's model can search the web, but not while the "
        "agent uses workspace tools."
    )
    web_fetch_enabled = serializers.BooleanField(
        help_text="Whether the agent may open web pages, which Baserow fetches."
    )
    available_trigger_types = serializers.ListField(
        child=serializers.CharField(),
        help_text="The trigger types offered on this instance, as service type "
        "names, including the ones the workspace's license locks.",
    )
    available_action_types = serializers.ListField(
        child=serializers.CharField(),
        help_text="The service types offered as agent actions on this instance, "
        "including the ones the workspace's license locks.",
    )
    max_actions = serializers.IntegerField(
        allow_null=True,
        help_text="How many actions the agent can have on this instance. Null is "
        "no limit.",
    )
    max_queued_trigger_runs = serializers.IntegerField(
        help_text="How many runs of a trigger that waits or runs in parallel can be "
        "queued on this instance; later firings are skipped. 0 or less is no limit."
    )
    max_parallel_trigger_runs = serializers.IntegerField(
        help_text="How many runs of a trigger that runs in parallel can go at once "
        "on this instance; later firings are queued. 0 or less is no limit."
    )
    errors = serializers.DictField(
        child=serializers.ChoiceField(
            choices=[error.value for error in AgentConfigurationErrorCode]
        )
    )

    @extend_schema_field(AgentToolSerializer(many=True))
    def get_available_tools(self, configuration: AgentConfiguration) -> list[dict]:
        """
        List the registered tools.

        :param configuration: The configuration being serialized.
        :return: Each tool's name, group, whether it changes data and whether the
            Agent's workspace can't use it.
        """

        return AgentHandler().get_available_tools(configuration.deactivated_tools)

    @extend_schema_field(AgentRunAsSerializer(allow_null=True))
    def get_run_as(self, configuration: AgentConfiguration) -> dict | None:
        """
        Serialize the identity from the configuration's resolved snapshot.

        :param configuration: The configuration being serialized.
        :return: The configured identity and status, or None when unset.
        """

        run_as = configuration.run_as
        if run_as.status == AgentRunAsState.UNSET:
            return None
        user = self.context.get("user")
        if (
            user is not None
            and is_identity(run_as.subject)
            and not UsagePermissions.allows(
                IdentityUsagePermissionsHandler.get(run_as.subject),
                user,
                IdentityHandler.get_workspace(run_as.subject),
            )
        ):
            return {"id": run_as.subject_id, "can_associate": False}
        return {
            "type": run_as.subject_type,
            "id": run_as.subject_id,
            "name": run_as.name,
            "trashed": run_as.status == AgentRunAsState.TRASHED,
            "status": run_as.status.value,
        }


class AgentConfigurationUpdateSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.ModelSerializer
):
    reasoning_effort = serializers.ChoiceField(
        choices=REASONING_EFFORT_CHOICES,
        allow_null=True,
        required=False,
        help_text="How much the model reasons before it replies. Null uses the "
        "model's default. A model that doesn't accept it uses the next higher "
        "effort it accepts, or its default.",
    )
    run_as_subject_type = serializers.ChoiceField(
        choices=RUN_AS_SUBJECT_TYPES,
        allow_null=True,
        required=False,
        help_text="The type of the identity the agent's tools act as. Provide it "
        "with run_as_subject_id; both null means no workspace access and clears "
        "the allowed tools.",
    )
    run_as_subject_id = serializers.IntegerField(
        allow_null=True,
        required=False,
        help_text="The id of the identity the agent's tools act as.",
    )
    allowed_tools = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="The names of all the tools the agent may call. Tools left out "
        "are turned off. Without a selected Run as identity, all tools stay off.",
    )
    suggested_messages = serializers.ListField(
        child=serializers.CharField(max_length=AGENT_SUGGESTED_MESSAGE_MAX_LENGTH),
        max_length=AGENT_SUGGESTED_MESSAGES_MAX,
        required=False,
        help_text="The messages a new conversation suggests, in display order.",
    )
    ask_first_tools = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="The allowed tools that require approval. Provide this list with "
        "allowed_tools. When it's left out, newly "
        "allowed tools that change data ask first and the other tools keep their "
        "setting.",
    )

    class Meta:
        model = AgentApplication
        fields = (
            "instructions",
            "provider_type",
            "model_identifier",
            "reasoning_effort",
            "run_as_subject_type",
            "run_as_subject_id",
            "allowed_tools",
            "web_search_enabled",
            "web_fetch_enabled",
            "ask_first_tools",
            "suggested_messages",
        )
        extra_kwargs = {
            "instructions": {
                "max_length": AGENT_TEXT_MAX_LENGTH,
                "trim_whitespace": False,
            },
        }

    def validate_allowed_tools(self, names: list[str]) -> list[str]:
        """
        Accept only registered tools.

        :param names: The requested tool names.
        :raises ValidationError: When a name isn't a tool.
        :return: The names without duplicates.
        """

        unknown = set(names) - set(agent_tool_type_registry.get_types())
        if unknown:
            raise serializers.ValidationError(
                f"Unknown tools: {', '.join(sorted(unknown))}."
            )
        return list(dict.fromkeys(names))

    validate_ask_first_tools = validate_allowed_tools

    def validate(self, values: dict) -> dict:
        """
        Require the run-as type and id together, both set or both null, and the
        tools that ask first to be among the allowed tools given with them.

        :param values: The validated fields.
        :raises ValidationError: When only one of the run-as fields is given or
            set, or a tool that asks first isn't allowed.
        :return: The validated fields.
        """

        values = super().validate(values)
        fields = AgentHandler.run_as_fields
        given = [field for field in fields if field in values]
        if given and (
            len(given) < len(fields)
            or len({values[field] is None for field in fields}) > 1
        ):
            raise serializers.ValidationError(
                "run_as_subject_type and run_as_subject_id must be set together."
            )
        if "ask_first_tools" in values:
            if "allowed_tools" not in values:
                raise serializers.ValidationError(
                    {"ask_first_tools": "Provide allowed_tools with ask_first_tools."}
                )
            not_allowed = set(values["ask_first_tools"]) - set(values["allowed_tools"])
            if not_allowed:
                raise serializers.ValidationError(
                    {
                        "ask_first_tools": "Tools that ask first must be allowed: "
                        f"{', '.join(sorted(not_allowed))}."
                    }
                )
        return values


def _run_id_representation(run_id: UUID | None) -> str | None:
    """
    A method field's value skips field serialization, and realtime payloads cross
    Celery, which keeps a ``UUID`` a ``UUID``, before msgpack, which can't pack one.
    """

    return serializers.UUIDField().to_representation(run_id) if run_id else None


class AgentConversationUserSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(source="first_name", read_only=True)


class AgentConversationSerializer(serializers.ModelSerializer):
    run_id = serializers.SerializerMethodField(
        help_text="The run writing a reply in this conversation, or null."
    )
    last_reply_failed = serializers.SerializerMethodField(
        help_text="Whether the latest reply in this conversation failed."
    )
    pending_approval_count = serializers.SerializerMethodField(
        help_text="The number of held tool calls in this conversation waiting for "
        "a decision."
    )
    shared = serializers.BooleanField(
        read_only=True,
        help_text="Whether everyone who may read the agent's conversations reads "
        "this one. Otherwise only its participants see it.",
    )
    started_by_trigger = serializers.BooleanField(
        read_only=True,
        help_text="Whether a trigger started this shared conversation, so only "
        "those who may continue triggered conversations send messages in it.",
    )
    is_example = serializers.BooleanField(
        read_only=True,
        help_text="Whether the conversation came with an import or a template as an "
        "example, so nobody of this instance started it or sent its messages.",
    )
    started_by_channel = serializers.BooleanField(
        read_only=True,
        help_text="Whether a visitor started this shared conversation through a "
        "channel, so nobody in the workspace sends messages in it.",
    )
    participants = serializers.SerializerMethodField(
        help_text="Who sees this private conversation: its owner and the people "
        "asked to approve its tool calls. Empty when it's shared."
    )
    owner = AgentConversationUserSerializer(
        source="owner_user",
        read_only=True,
        allow_null=True,
        help_text="The person who started the conversation. Null when a trigger "
        "started it or the person was deleted.",
    )
    trigger_id = serializers.IntegerField(
        read_only=True,
        allow_null=True,
        help_text="The trigger that started this conversation, or null.",
    )
    trigger_type = serializers.SerializerMethodField(
        help_text="The service type of the trigger that started this conversation, "
        "such as periodic, or null."
    )
    trigger_name = serializers.SerializerMethodField(
        help_text="The current name of the trigger that started this conversation, "
        "blank when it shows its type's default, or null."
    )

    class Meta:
        model = AgentConversation
        fields = (
            "id",
            "uuid",
            "title",
            "created_on",
            "updated_on",
            "run_id",
            "last_reply_failed",
            "pending_approval_count",
            "pinned",
            "is_test",
            "shared",
            "started_by_trigger",
            "is_example",
            "started_by_channel",
            "owner",
            "participants",
            "trigger_id",
            "trigger_type",
            "trigger_name",
        )

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_run_id(self, conversation: AgentConversation) -> str | None:
        return _run_id_representation(
            self.context.get("conversation_runs", {}).get(conversation.id)
        )

    @extend_schema_field(serializers.BooleanField())
    def get_last_reply_failed(self, conversation: AgentConversation) -> bool:
        return conversation.id in self.context.get("failed_conversation_ids", ())

    @extend_schema_field(serializers.IntegerField())
    def get_pending_approval_count(self, conversation: AgentConversation) -> int:
        return self.context.get("conversation_pending_approvals", {}).get(
            conversation.id, 0
        )

    @extend_schema_field(AgentConversationUserSerializer(many=True))
    def get_participants(self, conversation: AgentConversation) -> list[dict]:
        if conversation.shared:
            return []
        return AgentConversationUserSerializer(
            conversation.participants.all(), many=True
        ).data

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_trigger_type(self, conversation: AgentConversation) -> str | None:
        """
        Name the service type of the trigger that started the conversation, so a
        list can show its icon.

        :param conversation: The conversation being serialized.
        :return: The type name, or None once the trigger is permanently deleted.
        """

        trigger = conversation.trigger
        if trigger is None:
            return None
        return service_type_registry.get_by_model(trigger.service.specific_class).type

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_trigger_name(self, conversation: AgentConversation) -> str | None:
        """
        :param conversation: The conversation being serialized.
        :return: The name of the trigger that started it, or None once the trigger
            is permanently deleted.
        """

        trigger = conversation.trigger
        return None if trigger is None else trigger.name


def get_listed_conversation_context(
    conversation_ids: list[int],
    conversation_runs: dict[int, UUID] | None = None,
) -> dict[str, object]:
    """
    :param conversation_ids: The ids of the conversations to serialize.
    :param conversation_runs: The run replying in each, read when omitted.
    :return: The context ``AgentConversationSerializer`` needs to show each
        conversation as its list does.
    """

    handler = AgentHandler()
    if conversation_runs is None:
        conversation_runs = handler.get_conversation_runs(conversation_ids)
    return {
        "conversation_runs": conversation_runs,
        "failed_conversation_ids": handler.get_failed_conversation_ids(
            conversation_ids
        ),
        "conversation_pending_approvals": (
            handler.get_conversation_pending_approval_counts(conversation_ids)
        ),
    }


class AgentConversationUpdateSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    pinned = serializers.BooleanField(required=False)
    title = serializers.CharField(
        required=False,
        max_length=AgentConversation._meta.get_field("title").max_length,
    )


class AgentMessageStepItemErrorSerializer(serializers.Serializer):
    item = serializers.JSONField(help_text="The failed item's name or ID.")
    code = serializers.ChoiceField(choices=list(ToolErrorCode))
    message = serializers.CharField()


class AgentMessageStepSerializer(serializers.Serializer):
    presentation_type = serializers.CharField(required=False)
    id = serializers.CharField()
    tool = serializers.CharField()
    status = serializers.ChoiceField(choices=list(ChatRunStepStatus))
    error_code = serializers.ChoiceField(choices=list(ToolErrorCode), required=False)
    error_message = serializers.CharField(required=False)
    item_errors = AgentMessageStepItemErrorSerializer(many=True, required=False)
    changes_data = serializers.BooleanField()
    input = serializers.DictField()
    facts = serializers.DictField()


class AgentToolApprovalSerializer(serializers.ModelSerializer):
    tool = serializers.CharField(source="tool_name")

    class Meta:
        model = AgentToolApproval
        fields = ("id", "step_id", "pause", "tool", "status", "reason", "answer")


class AgentPendingReplySerializer(serializers.ModelSerializer):
    conversation = AgentConversationSerializer(read_only=True)
    approvals = AgentToolApprovalSerializer(source="pending_approvals", many=True)
    steps = serializers.SerializerMethodField()

    class Meta:
        model = AgentMessage
        fields = ("uuid", "conversation", "approvals", "steps")

    @extend_schema_field(AgentMessageStepSerializer(many=True))
    def get_steps(self, reply):
        pending = {item.step_id for item in reply.pending_approvals}
        return AgentMessageStepSerializer(
            [step for step in reply.steps or [] if step["id"] in pending], many=True
        ).data


class AgentMessageSerializer(serializers.ModelSerializer):
    sender = AgentConversationUserSerializer(
        read_only=True,
        allow_null=True,
        help_text="The person who sent the message, or whom the reply answers. "
        "Null for a trigger or a deleted user.",
    )
    stopped_by = AgentConversationUserSerializer(
        read_only=True,
        allow_null=True,
        help_text="The person who stopped the reply, if a person did and still exists.",
    )
    steps = AgentMessageStepSerializer(many=True, allow_null=True, read_only=True)
    approvals = AgentToolApprovalSerializer(
        many=True,
        read_only=True,
        help_text="The reply's held tool calls, joined to their steps by step_id, "
        "with the decision on each.",
    )
    run_id = serializers.SerializerMethodField(
        help_text=(
            "The run writing this reply, to follow its output: set while it runs "
            "and in the response that started it."
        )
    )
    plugin_data = serializers.SerializerMethodField(
        help_text="Data that plugins provide for this message, keyed by plugin type."
    )

    class Meta:
        model = AgentMessage
        fields = (
            "id",
            "uuid",
            "role",
            "sender",
            "content",
            "created_on",
            "status",
            "error_code",
            "stopped_by",
            "run_id",
            "steps",
            "approvals",
            "plugin_data",
        )
        read_only_fields = ("id",)

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_run_id(self, message: AgentMessage) -> str | None:
        return _run_id_representation(
            self.context.get("active_runs", {}).get(message.id)
        )

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_plugin_data(self, message: AgentMessage) -> dict:
        return self.context.get("plugin_data", {}).get(str(message.id), {})


class AgentMessageWithToolErrorsSerializer(AgentMessageSerializer):
    tool_errors = serializers.DictField(
        child=serializers.CharField(),
        required=False,
        allow_null=True,
        help_text="Failure details by step ID, available to builders of this agent.",
    )

    class Meta(AgentMessageSerializer.Meta):
        fields = (*AgentMessageSerializer.Meta.fields, "tool_errors")


class LeaveAgentConversationSerializer(serializers.Serializer):
    trashed = serializers.BooleanField(
        read_only=True,
        help_text="Whether the conversation went to the trash, as nobody else "
        "takes part in it.",
    )


class RequestAgentApprovalSerializer(serializers.Serializer):
    user_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=100,
        help_text="The workspace members to add, who may approve tool calls.",
    )


class AgentMessageContentSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    content = serializers.CharField(
        max_length=AGENT_TEXT_MAX_LENGTH, trim_whitespace=False
    )

    def validate_content(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError(
                "This field may not be blank.", code="blank"
            )
        return value


class AgentConversationCreateSerializer(AgentMessageContentSerializer):
    uuid = serializers.UUIDField()
    message_uuid = serializers.UUIDField()


class AgentMessageCreateSerializer(AgentMessageContentSerializer):
    uuid = serializers.UUIDField()


class AgentToolDecisionSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    id = serializers.IntegerField(help_text="The id of a pending approval.")
    approved = serializers.BooleanField(
        help_text="Whether the held call may run. A rejected call never runs."
    )
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=AGENT_REJECTION_REASON_MAX_LENGTH,
        help_text="Why the call is rejected. The agent reads it and, in a "
        "conversation a channel started, may pass it on to the visitor. Only "
        "accepted with a rejection, and refused when dismissing a question.",
    )
    answer = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=ASK_PERSON_ANSWER_MAX_LENGTH,
        help_text="The answer to a held question, passed on to the agent. Needed to "
        "answer a question; only accepted with `approved` true.",
    )

    def validate(self, values: dict) -> dict:
        """
        Accept a reason only for a rejection, and an answer only for an approval.

        :param values: The validated fields.
        :raises ValidationError: When an approval has a reason or a rejection has an
            answer.
        :return: The validated fields.
        """

        values = super().validate(values)
        if values["approved"] and "reason" in values:
            raise serializers.ValidationError(
                {"reason": "Only a rejection has a reason."}
            )
        if not values["approved"] and "answer" in values:
            raise serializers.ValidationError(
                {"answer": "Only an approval has an answer."}
            )
        return values


class AgentToolDecisionsSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    decisions = AgentToolDecisionSerializer(
        many=True,
        allow_empty=False,
        help_text="Decisions on pending approvals of the waiting reply, at most one "
        "per approval. The reply continues once none is pending.",
    )
    always_allow = serializers.BooleanField(
        default=False,
        help_text="Whether the tools of the approved calls stop asking first. Needs "
        "the permissions to update the agent's configuration.",
    )

    def validate_decisions(self, decisions: list[dict]) -> list[dict]:
        """
        Accept one decision per approval.

        :param decisions: The validated decisions.
        :raises ValidationError: When an approval is decided twice.
        :return: The decisions.
        """

        ids = [decision["id"] for decision in decisions]
        if len(set(ids)) < len(ids):
            raise serializers.ValidationError("Decide each approval once.")
        return decisions


class AgentMessageCreatedSerializer(serializers.Serializer):
    conversation = AgentConversationSerializer()
    message = AgentMessageSerializer()
    reply = AgentMessageSerializer(allow_null=True)


class AgentConversationCursorField(KeysetCursorField):
    def to_internal_value(self, data) -> AgentConversationCursor:
        value = serializers.CharField.to_internal_value(self, data)
        pinned, separator, position = value.partition(":")
        if separator and pinned not in ("0", "1"):
            raise serializers.ValidationError("Invalid cursor.")
        cursor = super().to_internal_value(position if separator else value)
        return AgentConversationCursor(
            value=cursor.value, id=cursor.id, pinned=separator != "" and pinned == "1"
        )


class AgentConversationsQuerySerializer(serializers.Serializer):
    pinned = serializers.BooleanField(required=False)
    has_pending_approvals = serializers.BooleanField(required=False)
    shared = serializers.BooleanField(required=False)
    started_by_trigger = serializers.BooleanField(required=False)
    started_by_channel = serializers.BooleanField(required=False)
    last_reply_failed = serializers.BooleanField(required=False)
    limit = serializers.IntegerField(
        default=20,
        min_value=1,
        max_value=100,
        help_text="Maximum number of conversations to return.",
    )
    cursor = AgentConversationCursorField(
        required=False,
        help_text="The `next_cursor` of the previous page, omitted for the first page.",
    )


class AgentConversationsResponseSerializer(serializers.Serializer):
    results = AgentConversationSerializer(many=True)
    next_cursor = serializers.CharField(
        allow_null=True,
        help_text="Pass as `cursor` to get the next page, `null` when no more "
        "conversations follow.",
    )


class AgentMessagePagination(PageNumberPagination):
    page_size = 50
