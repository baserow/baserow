"""The setup of an Agent as the Agent tools take it."""

from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.validators import no_url_validation
from baserow.contrib.agent.constants import (
    AGENT_SUGGESTED_MESSAGE_MAX_LENGTH,
    AGENT_SUGGESTED_MESSAGES_MAX,
    AGENT_TRIGGER_DEFAULT_BATCH_SIZE,
    AGENT_TRIGGER_MAX_BATCH_SIZE,
    AGENT_TRIGGER_NAME_MAX_LENGTH,
    REASONING_EFFORT_CHOICES,
)
from baserow.contrib.agent.validators import AGENT_TEXT_MAX_LENGTH
from baserow.core.tools.types import BaseModel

IDENTITY_NAME_MAX_LENGTH = 150
# The limits of the Agent action API.
ACTION_DESCRIPTION_MAX_LENGTH = 10000
ACTION_MAX_INPUTS = 100
INPUT_DESCRIPTION_MAX_LENGTH = 2000
# How an Agent without a reasoning effort of its own is read and sent.
DEFAULT_REASONING_EFFORT = "default"
ONLY_A_PERSON_TURNS_A_CHANNEL_ON = (
    "Only a person turns a channel on, in the Agent's Configuration in Baserow. To "
    "turn one off, use turn_off_channels."
)
ONLY_A_PERSON_TURNS_A_TRIGGER_ON = (
    "Only a person turns a trigger on, in the Agent's Configuration in Baserow. To "
    "turn one off, use turn_off_triggers."
)
ONLY_A_PERSON_CHANGES_ASK_FIRST = (
    "Only a person changes ask_first, in the Agent's Configuration in Baserow. An "
    "action that changes data asks first after any change made here."
)
CallableName = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
]
# Names are saved trimmed, so they are read trimmed too.
Trimmed = StringConstraints(strip_whitespace=True)
SuggestedMessage = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=AGENT_SUGGESTED_MESSAGE_MAX_LENGTH,
    ),
]


class RefusesWhatAPersonSets(BaseModel):
    """Says who sets a value a tool doesn't take, instead of only refusing it."""

    set_by_a_person: ClassVar[dict[str, str]] = {}
    """The refusal of each such value, by name."""

    @model_validator(mode="before")
    @classmethod
    def _says_who_sets_it(cls, data: Any) -> Any:
        for name, refusal in cls.set_by_a_person.items():
            if isinstance(data, dict) and name in data:
                raise ValueError(refusal)
        return data


class NewIdentity(BaseModel):
    """Its workspace role is the lowest that covers the Agent's tools and actions."""

    name: Annotated[str, Trimmed] = Field(
        min_length=1,
        max_length=IDENTITY_NAME_MAX_LENGTH,
        description="The identity's name, usually the Agent's name. No links.",
    )

    @field_validator("name")
    @classmethod
    def _like_the_identities_api(cls, name: str) -> str:
        try:
            no_url_validation(name)
        except DRFValidationError as exc:
            raise ValueError("An identity's name can't contain a link.") from exc
        return name


class TriggerSettings(RefusesWhatAPersonSets):
    """What every trigger type has besides its own fields."""

    set_by_a_person = {"enabled": ONLY_A_PERSON_TURNS_A_TRIGGER_ON}

    name: Annotated[str, Trimmed] | None = Field(
        default=None,
        max_length=AGENT_TRIGGER_NAME_MAX_LENGTH,
        description="The trigger's name. Blank shows a default worded by its type.",
    )
    message: str | dict[str, str] | None = Field(
        default=None,
        description="Leave it blank so each run opens with the event: the rows that "
        "changed, the webhook request, the email, the comment or the time. A text "
        "replaces the event, and the Agent no longer knows, for example, which rows "
        'changed. To add a text to the event, send a formula: {"formula": '
        "\"concat('Triage these: ', get('trigger.rows'))\"}. It can read the type's "
        "event_paths, from describe in list_agent_options, and what is in them, such "
        "as trigger.body.email. Any other path reads as empty.",
    )
    on_overlap: Literal["skip", "wait", "parallel"] | None = Field(
        default=None,
        description="What an event does while the Agent still replies to an earlier "
        "one: skip ignores it, wait queues it, parallel starts it at once. Left out "
        "of a new trigger, it is wait when no event may be lost, as with rows, and "
        "skip otherwise.",
    )
    batch_size: int | None = Field(
        default=None,
        ge=1,
        le=AGENT_TRIGGER_MAX_BATCH_SIZE,
        description="How many rows of one event each conversation gets: a larger "
        "event starts several. Only for a rows trigger. "
        f"{AGENT_TRIGGER_DEFAULT_BATCH_SIZE} on a new trigger.",
    )
    may_ask_person: bool | None = Field(
        default=None,
        description="Whether a run may pause to ask the workspace's members a "
        "question. True on a new trigger.",
    )


class NewTrigger(TriggerSettings):
    """A trigger to add. It is added turned off."""

    type: str = Field(
        description="A trigger type from list_agent_options, such as periodic."
    )
    service: dict[str, Any] = Field(
        default_factory=dict,
        description="The values of the type's own fields, by name, such as "
        '{"table_id": 5}. Read the fields with describe in list_agent_options. A '
        "schedule runs at 00:00 unless you send hour and minute, and in the user's "
        "timezone unless you send timezone.",
    )


class TriggerChange(TriggerSettings):
    """A change to a trigger. What is left out, or has its current value, stays."""

    trigger_id: int = Field(description="The trigger to change, from get_agent.")
    service: dict[str, Any] | None = Field(
        default=None,
        description="Only the values to change of the type's own fields, by name, "
        'such as {"hour": 9}. get_agent shows the current ones.',
    )


class ActionInput(BaseModel):
    """A value the Agent fills in each time it calls the action."""

    name: CallableName = Field(
        description="What formulas read it by, as in get('tool_input.company'): "
        "letters, numbers and underscores, not starting with a number."
    )
    type: Literal["string", "email", "number", "boolean"] = Field(
        default="string", description="What kind of value it takes."
    )
    description: str = Field(
        default="",
        max_length=INPUT_DESCRIPTION_MAX_LENGTH,
        description="Tells the Agent what to fill in.",
    )
    required: bool = Field(
        default=True, description="Whether each call must fill it in."
    )


class ActionSettings(RefusesWhatAPersonSets):
    """What every action type has besides its own fields."""

    set_by_a_person = {"ask_first": ONLY_A_PERSON_CHANGES_ASK_FIRST}

    description: str | None = Field(
        default=None,
        max_length=ACTION_DESCRIPTION_MAX_LENGTH,
        description="When the Agent should use it. Left out of a new action, it is "
        "the starter's.",
    )
    inputs: list[ActionInput] | None = Field(
        default=None,
        max_length=ACTION_MAX_INPUTS,
        description="What the Agent fills in at each call. The list you send "
        "replaces the whole list. An input that keeps its name keeps the formulas "
        "that read it, and another name is another input: to rename or remove one "
        "that a formula reads, send that formula again in the same call. Left out "
        "of a new action, they are the starter's.",
    )
    integration_id: int | None = Field(
        default=None,
        description="The integration that holds the credentials, from "
        "list_agent_options with the agent_id. Its secret is entered by the user, "
        "never here. Null changes nothing: only the user takes an integration away, in "
        "the Agent's Configuration. Not for a type that works on a Baserow table.",
    )


class NewAction(ActionSettings):
    """An action to add. It starts as the starter of its type."""

    type: str = Field(
        description="An action type from list_agent_options, such as http_request."
    )
    name: CallableName = Field(
        description="The tool name the Agent calls: up to 64 letters, numbers and "
        "underscores, starting with a letter or underscore."
    )
    enabled: bool = Field(
        default=True,
        description="Whether the Agent can call it once nothing is missing. An "
        "incomplete action stays off whatever you send.",
    )
    service: dict[str, Any] = Field(
        default_factory=dict,
        description="The values of the type's own fields, by name, such as "
        '{"url": "https://api.example.com/leads"}. Read the fields and the starter '
        "with describe in list_agent_options: a field you leave out keeps the "
        "starter's value, and its formula is emptied when it reads an input you left "
        "out of inputs.",
    )


class ActionChange(ActionSettings):
    """A change to an action. What is left out, or has its current value, stays."""

    action_id: int = Field(description="The action to change, from get_agent.")
    name: CallableName | None = Field(
        default=None, description="The new tool name the Agent calls it by."
    )
    enabled: bool | None = Field(
        default=None,
        description="Whether the Agent can call it. An action that was added "
        "incomplete is off: send true with what was missing. One that misses "
        "something stays off.",
    )
    service: dict[str, Any] | None = Field(
        default=None,
        description="Only the values to change of the type's own fields, by name. A "
        "list of rows replaces the whole list: to keep a row, send it back exactly "
        "as get_agent shows it, also when its value is hidden. Another table_id "
        "drops the filters, sortings and field values of the old table: send new ones "
        "in the same call.",
    )


class ChannelValues(RefusesWhatAPersonSets):
    """What a channel to add and a change to one share."""

    set_by_a_person = {"enabled": ONLY_A_PERSON_TURNS_A_CHANNEL_ON}


class NewChannel(ChannelValues):
    """A channel to add. It is added turned off."""

    type: str = Field(
        description="A channel type from list_agent_options, such as public_chat."
    )
    values: dict[str, Any] = Field(
        default_factory=dict,
        description="The values of the type's own fields, by name, such as "
        '{"title": "Help"}. Read the fields with describe in list_agent_options. A '
        "password is only set by the user.",
    )


class ChannelChange(ChannelValues):
    """A change to a channel. What is left out, or has its current value, stays."""

    channel_id: int = Field(description="The channel to change, from get_agent.")
    values: dict[str, Any] = Field(
        description="Only the values to change, by name, as get_agent shows them. "
        "The channel's address and password stay."
    )


class ConnectedToolChange(BaseModel):
    """The tools of one connected app to turn on or off. The others stay."""

    server_id: int = Field(description="The connected app, from get_agent.")
    turn_on: list[str] = Field(
        default_factory=list,
        description="Names of tools to turn on. Each asks first at every call. One "
        "whose changed_since_review is true has to be reviewed by the user.",
    )
    turn_off: list[str] = Field(
        default_factory=list, description="Names of tools to turn off."
    )

    @model_validator(mode="after")
    def _is_consistent(self) -> "ConnectedToolChange":
        both = sorted(set(self.turn_on) & set(self.turn_off))
        if both:
            raise ValueError(f"{', '.join(both)} is in turn_on and turn_off.")
        return self


def _check_changed_once(kind: str, changed: list[int], removed: list[int]) -> None:
    """
    :param kind: What the IDs are of, such as `trigger`.
    :param changed: The ID in each change.
    :param removed: The IDs to delete.
    :raises ValueError: When an item is changed twice, or changed and deleted.
    """

    for item_id in changed:
        if changed.count(item_id) > 1:
            raise ValueError(f"Send every change to {kind} {item_id} in one item.")
        if item_id in removed:
            raise ValueError(
                f"Send {kind} {item_id} in update_{kind}s or remove_{kind}s, not both."
            )


class AgentSetup(BaseModel):
    """An Agent's setup, or the part of it to change. Unset values stay as they are."""

    name: Annotated[str, Trimmed] | None = Field(
        default=None, description="Required to create."
    )
    instructions: str | None = Field(
        default=None,
        max_length=AGENT_TEXT_MAX_LENGTH,
        description="What the Agent does, naming the real tables and fields.",
    )
    run_as_identity_id: int | None = Field(
        default=None,
        description="An existing identity the Agent acts as, from "
        "list_agent_options. Null changes nothing: only the user takes the identity "
        "away, in the Agent's Configuration.",
    )
    new_identity: NewIdentity | None = Field(
        default=None,
        description="Create an identity for the Agent to act as. Only when "
        "list_agent_options says the user can create one.",
    )
    grant_tools: list[str] = Field(
        default_factory=list,
        description="Tools to allow, from list_agent_options. The Agent's other "
        "tools stay as they are. A tool that changes data asks first.",
    )
    revoke_tools: list[str] = Field(
        default_factory=list, description="Allowed tools to take away."
    )
    provider_type: str | None = Field(
        default=None,
        description="With model_identifier, a model from list_agent_options. Unset "
        "on a new Agent picks the first enabled model.",
    )
    model_identifier: str | None = Field(
        default=None, description="Listed with provider_type: send both."
    )
    reasoning_effort: (
        Literal[DEFAULT_REASONING_EFFORT, *REASONING_EFFORT_CHOICES] | None
    ) = Field(
        default=None,
        description="How much the model reasons before it replies. More gives better "
        "answers to hard requests, but takes longer and costs more. default is the "
        "model's own.",
    )
    suggested_messages: list[SuggestedMessage] | None = Field(
        default=None,
        max_length=AGENT_SUGGESTED_MESSAGES_MAX,
        description="Messages a person can start a conversation with, in the order "
        "they are shown. The list you send replaces the whole list, and an empty one "
        "removes them.",
    )
    web_search_enabled: bool | None = Field(
        default=None, description="Whether the Agent can search the web."
    )
    web_fetch_enabled: bool | None = Field(
        default=None,
        description="Only false: the user turns web fetch on in the Agent's "
        "Configuration.",
    )
    add_triggers: list[NewTrigger] = Field(
        default_factory=list,
        description="Triggers to add. Each is added turned off: the user turns it on "
        "in the Agent's Configuration.",
    )
    update_triggers: list[TriggerChange] = Field(
        default_factory=list,
        description="Changes to the Agent's triggers. A trigger whose values really "
        "change is turned off: the user turns it back on in the Agent's "
        "Configuration.",
    )
    turn_off_triggers: list[int] = Field(
        default_factory=list,
        description="The trigger_id, from get_agent, of each trigger to turn off.",
    )
    remove_triggers: list[int] = Field(
        default_factory=list,
        description="The trigger_id, from get_agent, of each trigger to delete.",
    )
    add_actions: list[NewAction] = Field(
        default_factory=list,
        description="Actions to add. One that changes data asks first at every call. "
        "One that misses something is added turned off, and its missing says what, by "
        "field: required (empty), invalid (a wrong value, or a formula that reads more "
        "than the action's inputs), unavailable (gone, or the Agent's identity can't "
        "read it), forbidden (the identity can read the table but not change its rows) "
        "or fixed_host (the url has to start with a fixed address up to the host).",
    )
    update_actions: list[ActionChange] = Field(
        default_factory=list,
        description="Changes to the Agent's actions. An action that changes data "
        "asks first again after any change, also when the user had turned that off.",
    )
    remove_actions: list[int] = Field(
        default_factory=list,
        description="The action_id, from get_agent, of each action to delete.",
    )
    add_channels: list[NewChannel] = Field(
        default_factory=list,
        description="Channels to add, where people outside the workspace talk to the "
        "Agent. Each is added turned off: the user turns it on in the Agent's "
        "Configuration.",
    )
    update_channels: list[ChannelChange] = Field(
        default_factory=list,
        description="Changes to the Agent's channels. A channel whose values really "
        "change is turned off: the user turns it back on in the Agent's "
        "Configuration.",
    )
    turn_off_channels: list[int] = Field(
        default_factory=list,
        description="The channel_id, from get_agent, of each channel to turn off.",
    )
    remove_channels: list[int] = Field(
        default_factory=list,
        description="The channel_id, from get_agent, of each channel to delete.",
    )
    connected_tools: list[ConnectedToolChange] = Field(
        default_factory=list,
        description="Tools of the Agent's connected apps to turn on or off. Only the "
        "user connects or removes an app, in the Agent's Configuration, as that "
        "needs its credentials.",
    )

    @model_validator(mode="after")
    def _is_consistent(self) -> "AgentSetup":
        if self.new_identity and self.run_as_identity_id:
            raise ValueError("Send run_as_identity_id or new_identity, not both.")
        both = sorted(set(self.grant_tools) & set(self.revoke_tools))
        if both:
            raise ValueError(
                f"{', '.join(both)} is in grant_tools and revoke_tools: send each "
                "tool in one of them."
            )
        _check_changed_once(
            "trigger",
            [change.trigger_id for change in self.update_triggers],
            self.remove_triggers,
        )
        _check_changed_once(
            "action",
            [change.action_id for change in self.update_actions],
            self.remove_actions,
        )
        _check_changed_once(
            "channel",
            [change.channel_id for change in self.update_channels],
            self.remove_channels,
        )
        _check_changed_once(
            "connected app", [change.server_id for change in self.connected_tools], []
        )
        return self
