from enum import StrEnum
from typing import Any

from drf_spectacular.extensions import OpenApiSerializerExtension
from drf_spectacular.plumbing import force_instance
from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from baserow.contrib.integrations.local_baserow.api.serializers import (
    LocalBaserowTableServiceFilterGroupSerializer,
)
from baserow.contrib.integrations.local_baserow.service_filters.registries import (
    service_filter_target_type_registry,
)
from baserow.core.formula.serializers import BaserowFormulaObjectSerializer
from baserow_enterprise.assistant.models import AssistantChat, AssistantChatPrediction
from baserow_enterprise.assistant.types import (
    AssistantMessageType,
    AssistantMessageUnion,
)


class AssistantChatsRequestSerializer(serializers.Serializer):
    workspace_id = serializers.IntegerField()
    offset = serializers.IntegerField(default=0, min_value=0)
    limit = serializers.IntegerField(default=100, max_value=100, min_value=1)


class UIContextApplicationSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="The unique ID of the application.")
    name = serializers.CharField(help_text="The name of the application.")


class UIContextTableSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The ID of the table.")
    name = serializers.CharField(help_text="The name of the table.")


class UIContextViewSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The ID of the view.")
    name = serializers.CharField(help_text="The name of the view.")
    type = serializers.CharField(help_text="The type of the view.")


class UIContextWorkspaceSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The ID of the workspace.")
    name = serializers.CharField(help_text="The name of the workspace.")


class UIContextPageSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="The unique ID of the page.")
    name = serializers.CharField(help_text="The name of the page.")


class UIContextElementSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The ID of the element.")
    type = serializers.CharField(help_text="The type of the element.")
    data_source_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="The data source the element reads from: its own, or the one of "
        "the collection element containing it.",
    )


class UIContextWorkflowSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="The unique ID of the workflow.")
    name = serializers.CharField(help_text="The name of the workflow.")


class ServiceFilterTargetSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=[],
        help_text="What owns the service whose filters must change.",
    )
    id = serializers.IntegerField(
        help_text="The id of the data source or automation node."
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The kinds are registered by the applications when they're ready.
        self.fields["kind"].choices = service_filter_target_type_registry.get_types()


class UIContextServiceFilterSerializer(ServiceFilterTargetSerializer):
    table_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    name = serializers.CharField(allow_blank=True)


class UIContextSerializer(serializers.Serializer):
    service_filter = UIContextServiceFilterSerializer(required=False)
    workspace = UIContextWorkspaceSerializer()
    # database builder context
    database = UIContextApplicationSerializer(
        required=False,
        help_text="The application the user is currently in, e.g. 'database'.",
    )
    table = UIContextTableSerializer(
        required=False,
        help_text="The table the user is currently viewing, if any.",
    )
    view = UIContextViewSerializer(
        required=False,
        help_text="The view the user is currently viewing, if any.",
    )
    # application builder context
    application = UIContextApplicationSerializer(
        required=False,
        help_text="The application the user is currently in, e.g. 'application'.",
    )
    page = UIContextPageSerializer(
        required=False,
        help_text="The page the user is currently viewing, if any.",
    )
    element = UIContextElementSerializer(
        required=False,
        help_text="The element selected in the page editor, if any.",
    )
    # automation builder context
    automation = UIContextApplicationSerializer(
        required=False,
        help_text="The application the user is currently in, e.g. 'automation'.",
    )
    workflow = UIContextWorkflowSerializer(
        required=False,
        help_text="The workflow the user is currently viewing, if any.",
    )
    # dashboard builder context
    dashboard = UIContextApplicationSerializer(
        required=False,
        help_text="The application the user is currently in, e.g. 'dashboard'.",
    )
    # agent builder context
    agent = UIContextApplicationSerializer(
        required=False,
        help_text="The Agent the user is currently in, if any.",
    )
    # user context
    timezone = serializers.CharField(
        required=False,
        help_text="The timezone of the user, e.g. 'Europe/Amsterdam'.",
        default="UTC",
    )


class AssistantMessageRequestSerializer(serializers.Serializer):
    content = serializers.CharField(
        help_text="The content of the message.",
    )
    ui_context = UIContextSerializer(
        help_text=(
            "The UI context related to what the user was looking at when the "
            "message was sent."
        ),
    )
    tab_id = serializers.CharField(
        default="",
        allow_blank=True,
        max_length=64,
        help_text=(
            "This tab's id; only the tab that sent the message receives Kuma's "
            "navigation."
        ),
    )


@extend_schema_serializer(deprecate_fields=["status"])
class AssistantChatSerializer(serializers.ModelSerializer):
    chat_id = serializers.IntegerField(
        source="id",
        read_only=True,
        help_text="The id of the chat, the `chat_id` of its `chat_runs` page.",
    )

    class Meta:
        model = AssistantChat
        fields = (
            "uuid",
            "chat_id",
            "user_id",
            "workspace_id",
            "title",
            "status",
            "created_on",
            "updated_on",
        )
        extra_kwargs = {
            "status": {
                "help_text": "Deprecated: always `idle`, removed in the next version."
            }
        }


class AssistantMessageRole(StrEnum):
    HUMAN = "human"
    AI = "ai"


class AiMessageSerializer(serializers.Serializer):
    id = serializers.IntegerField(
        help_text="The unique ID of the message.", required=False
    )
    type = serializers.CharField(default=AssistantMessageType.AI_MESSAGE)
    content = serializers.CharField(help_text="The content of the AI message.")
    timestamp = serializers.DateTimeField(
        required=False, help_text="The timestamp of the message."
    )
    sources = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text=(
            "The list of relevant source URLs referenced in the knowledge. Can be empty or null."
        ),
    )
    onboarding_target = serializers.JSONField(
        required=False,
        allow_null=True,
        help_text="The table created during onboarding, opened when the run ends.",
    )
    can_submit_feedback = serializers.BooleanField(
        default=False,
        help_text=(
            "Whether the user can submit feedback for this message. "
            "Only true for messages with an associated prediction."
        ),
    )
    human_sentiment = serializers.ChoiceField(
        required=False,
        allow_null=True,
        choices=["LIKE", "DISLIKE"],
        help_text="The sentiment for the message, if it has been rated.",
    )
    run_status = serializers.CharField(
        required=False,
        allow_null=True,
        help_text=(
            "How the run that wrote this message ended when it didn't complete: "
            "`cancelled` or `failed`. Null for a complete answer."
        ),
    )
    error_code = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=(
            "Why that run failed or stopped: `interrupted`, `not_started`, "
            "`timeout`, `failed`, `model_unavailable` or `access_lost`."
        ),
    )


class AiThinkingSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_THINKING)
    content = serializers.CharField(
        default="The AI is thinking...",
        help_text=("The message to show while the AI is thinking"),
    )


class AiReasoningSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_REASONING)
    content = serializers.CharField(
        help_text="The reasoning content of the AI message."
    )


class AiNavigationSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_NAVIGATION)
    location = serializers.DictField(help_text=("The location to navigate to."))


class AiErrorMessageSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_ERROR)
    code = serializers.CharField(
        help_text="A short error code that can be used to identify the error."
    )
    content = serializers.CharField(help_text="The error message content.")


class ChatTitleMessageSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.CHAT_TITLE)
    content = serializers.CharField(help_text="The chat title message content.")


class AiStartedSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_STARTED)
    message_id = serializers.CharField(
        help_text="The ID of the message being generated."
    )


class AiCancelledSerializer(serializers.Serializer):
    type = serializers.CharField(default=AssistantMessageType.AI_CANCELLED)
    message_id = serializers.CharField(
        help_text="The ID of the message that was cancelled."
    )


class HumanMessageSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="The unique ID of the message.")
    type = serializers.CharField(default=AssistantMessageType.HUMAN)
    content = serializers.CharField(help_text="The content of the human message.")
    timestamp = serializers.DateTimeField(
        required=False, help_text="The timestamp of the message."
    )


TYPE_SERIALIZER_MAP = {
    AssistantMessageType.CHAT_TITLE: ChatTitleMessageSerializer,
    AssistantMessageType.HUMAN: HumanMessageSerializer,
    AssistantMessageType.AI_MESSAGE: AiMessageSerializer,
    AssistantMessageType.AI_THINKING: AiThinkingSerializer,  # Update the satus bar in the UI
    AssistantMessageType.AI_REASONING: AiReasoningSerializer,  # Show reasoning steps before the final answer
    AssistantMessageType.AI_NAVIGATION: AiNavigationSerializer,
    AssistantMessageType.AI_ERROR: AiErrorMessageSerializer,
    AssistantMessageType.AI_STARTED: AiStartedSerializer,
    AssistantMessageType.AI_CANCELLED: AiCancelledSerializer,
}


class AssistantMessageSerializer(serializers.Serializer):
    type = serializers.ChoiceField(
        choices=[(msg_type, msg_type) for msg_type in TYPE_SERIALIZER_MAP.keys()],
        required=False,
        help_text=(
            "The type of the message content. Used to distinguish how the content "
            "of the message is used in the frontend."
        ),
    )

    def to_representation(self, instance):
        # Handle both dict and object instances
        if isinstance(instance, dict):
            msg_type = instance.get("type")
            data = instance
        else:
            msg_type = getattr(instance, "type", None)
            # Convert Pydantic model to dict if needed
            if hasattr(instance, "model_dump"):
                data = instance.model_dump()
            else:
                data = instance

        # Get the appropriate serializer for this message type
        serializer_class = TYPE_SERIALIZER_MAP.get(msg_type)
        if serializer_class:
            # Use the type-specific serializer to represent the data
            return serializer_class(data).data

        # Fallback for unknown types
        return {"type": msg_type}

    @classmethod
    def can_serialize(cls, message: AssistantMessageUnion) -> bool:
        return message.type in TYPE_SERIALIZER_MAP

    @classmethod
    def from_assistant_message(
        cls, message: AssistantMessageUnion
    ) -> "AssistantMessageSerializer":
        if message.type not in TYPE_SERIALIZER_MAP:
            raise ValueError(
                f"Unknown message type {message.type}. Cannot serialize. "
                "Did you forget to add it to TYPE_SERIALIZER_MAP?"
            )

        serializer = cls(data=message.model_dump())
        serializer.is_valid(raise_exception=True)
        return serializer


class AssistantChatMessagesSerializer(serializers.Serializer):
    chat_title = serializers.CharField(
        allow_blank=True, help_text="The chat's current title."
    )
    chat_id = serializers.IntegerField(help_text="The id of the chat.")
    messages = AssistantMessageSerializer(many=True)
    active_run = serializers.JSONField(allow_null=True)
    latest_run = serializers.JSONField(allow_null=True)

    def to_representation(self, instance: dict[str, Any]) -> dict[str, Any]:
        messages = [
            message
            for message in instance["messages"]
            if hasattr(message, "type")
            and AssistantMessageSerializer.can_serialize(message)
        ]
        return {
            "chat_id": instance["chat_id"],
            "chat_title": instance["chat_title"],
            "messages": AssistantMessageSerializer(messages, many=True).data,
            "active_run": instance["active_run"],
            "latest_run": instance["latest_run"],
        }


# Custom extension to make drf-spectacular use the polymorphic serializer
class AssistantMessageSerializerExtension(OpenApiSerializerExtension):
    target_class = (
        "baserow_enterprise.api.assistant.serializers.AssistantMessageSerializer"
    )

    def map_serializer(self, auto_schema, direction):
        return self._map_serializer(auto_schema, direction, TYPE_SERIALIZER_MAP)

    def _map_serializer(self, auto_schema, direction, mapping):
        sub_components = []

        for key, serializer_class in mapping.items():
            sub_serializer = force_instance(serializer_class)
            resolved = auto_schema.resolve_serializer(sub_serializer, direction)
            schema = resolved.ref

            if isinstance(schema, list):
                for item in schema:
                    sub_components.append((key, item))
            else:
                sub_components.append((key, schema))

        return {
            "oneOf": [schema for _, schema in sub_components],
            "discriminator": {
                "propertyName": "type",
                "mapping": {
                    key: value["$ref"]
                    for key, value in sub_components
                    if isinstance(value, dict) and "$ref" in value
                },
            },
        }


class AssistantRateChatMessageSerializer(serializers.Serializer):
    sentiment = serializers.ChoiceField(
        required=True,
        allow_null=True,
        choices=["LIKE", "DISLIKE"],
        help_text="The sentiment for the message.",
    )
    feedback = serializers.CharField(
        help_text="Optional feedback about the message.",
        required=False,
        allow_blank=True,
        allow_null=True,
    )

    def to_internal_value(self, data):
        validated_data = super().to_internal_value(data)
        validated_data["sentiment"] = AssistantChatPrediction.SENTIMENT_MAP.get(
            data.get("sentiment")
        )
        # Additional feedback is only allowed for DISLIKE sentiment
        if data["sentiment"] != "DISLIKE":
            validated_data["feedback"] = ""
        return validated_data


class OnboardingPromptSuggestionsRequestSerializer(serializers.Serializer):
    industry = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=48,
        help_text="The industry the user works in.",
    )
    team = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=48,
        help_text="The team the user is part of.",
    )
    language = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=10,
        help_text=(
            "ISO 639 language code the suggestions must be written in. Falls back "
            "to the language of the user's profile."
        ),
    )


class OnboardingPromptSuggestionSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Short label describing the suggestion.")
    prompt = serializers.CharField(
        help_text="The prompt that can be used to create the database."
    )


class OnboardingPromptSuggestionsSerializer(serializers.Serializer):
    suggestions = OnboardingPromptSuggestionSerializer(many=True)


class DraftFilterValueSerializer(BaserowFormulaObjectSerializer):
    formula = serializers.CharField(allow_blank=True, trim_whitespace=False)

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        return {
            key: value for key, value in values.items() if key in data or key == "mode"
        }


class DraftFilterSerializer(serializers.Serializer):
    id = serializers.CharField()
    field = serializers.IntegerField()
    type = serializers.CharField()
    value = DraftFilterValueSerializer()
    group = serializers.CharField(allow_null=True, default=None)


class FilterDraftSerializer(serializers.Serializer):
    filters = DraftFilterSerializer(many=True)
    filter_groups = LocalBaserowTableServiceFilterGroupSerializer(many=True)
    filter_type = serializers.ChoiceField(choices=["AND", "OR"])


class ServiceFiltersRequestSerializer(ServiceFilterTargetSerializer):
    prompt = serializers.CharField(
        max_length=2000,
        help_text="What to change in the filters, in the user's words.",
    )
    table_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="The table picked in the editor when the data source or node has "
        "no table saved yet. The filters are made for it, and it's saved with them.",
    )


class DraftTurnSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=2000)
    summary = serializers.CharField(max_length=2000, allow_blank=True)


class DraftServiceFiltersRequestSerializer(ServiceFiltersRequestSerializer):
    previous_turns = DraftTurnSerializer(many=True, max_length=4, required=False)
    draft = FilterDraftSerializer()


class RuntimeFormulaReferenceSerializer(serializers.Serializer):
    path = serializers.CharField(max_length=1024)
    name = serializers.CharField(max_length=255)
    type = serializers.CharField(max_length=64)


class RuntimeFormulaDraftSerializer(serializers.Serializer):
    formula = serializers.CharField(
        max_length=100000, allow_blank=True, trim_whitespace=False
    )
    mode = serializers.ChoiceField(choices=["simple", "advanced"])


class RuntimeFormulaActionParameters(serializers.Serializer):
    previous_turns = DraftTurnSerializer(many=True, max_length=4, required=False)
    workspace_id = serializers.IntegerField(min_value=1)
    draft = RuntimeFormulaDraftSerializer()
    allow_advanced = serializers.BooleanField()
    references = serializers.ListField(
        child=RuntimeFormulaReferenceSerializer(), max_length=256
    )


class AgentInstructionsDraftSerializer(serializers.Serializer):
    instructions = serializers.CharField(
        max_length=100000, allow_blank=True, trim_whitespace=False
    )


class AgentInstructionsActionParameters(serializers.Serializer):
    workspace_id = serializers.IntegerField(min_value=1)
    previous_turns = DraftTurnSerializer(many=True, max_length=4, required=False)
    agent_name = serializers.CharField(max_length=255, allow_blank=True)
    draft = AgentInstructionsDraftSerializer()


class ViewActionParameters(serializers.Serializer):
    view_id = serializers.IntegerField(min_value=1)
    previous_turns = DraftTurnSerializer(many=True, max_length=4, required=False)


ACTION_PARAMETERS = {
    "edit_view_filters": ViewActionParameters,
    "add_row_color": ViewActionParameters,
    "edit_view_sorts": ViewActionParameters,
    "edit_view_group_bys": ViewActionParameters,
    "update_service_filters": ServiceFiltersRequestSerializer,
    "draft_service_filters": DraftServiceFiltersRequestSerializer,
    "generate_runtime_formula": RuntimeFormulaActionParameters,
    "generate_agent_instructions": AgentInstructionsActionParameters,
}


class AssistantActionRequestSerializer(serializers.Serializer):
    """Validate the common envelope and the selected action's parameters."""

    action = serializers.ChoiceField(choices=list(ACTION_PARAMETERS))
    prompt = serializers.CharField(max_length=2000)
    parameters = serializers.DictField()

    def validate(self, attrs):
        serializer = ACTION_PARAMETERS[attrs["action"]](
            data={**attrs["parameters"], "prompt": attrs["prompt"]}
        )
        serializer.is_valid(raise_exception=True)
        attrs["parameters"] = serializer.validated_data
        return attrs


class AssistantActionResponseSerializer(serializers.Serializer):
    """Common outcome with optional action-specific data."""

    changed = serializers.BooleanField()
    summary = serializers.CharField()
    result = serializers.DictField()
