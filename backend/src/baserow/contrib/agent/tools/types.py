"""The setup of an Agent as the Agent tools take it."""

from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.validators import no_url_validation
from baserow.contrib.agent.constants import (
    AGENT_TRIGGER_DEFAULT_BATCH_SIZE,
    AGENT_TRIGGER_MAX_BATCH_SIZE,
    AGENT_TRIGGER_NAME_MAX_LENGTH,
)
from baserow.contrib.agent.validators import AGENT_TEXT_MAX_LENGTH
from baserow.core.tools.types import BaseModel

ACTION_TYPES = ("smtp_email", "http_request")
IDENTITY_NAME_MAX_LENGTH = 150
# The limits of the Agent action API.
ACTION_DESCRIPTION_MAX_LENGTH = 10000
ONLY_A_PERSON_TURNS_A_TRIGGER_ON = (
    "Only a person turns a trigger on, in the Agent's Configuration in Baserow. To "
    "turn one off, use turn_off_triggers."
)
# Names are saved trimmed, so they are read trimmed too.
Trimmed = StringConstraints(strip_whitespace=True)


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
    """Its workspace role is the lowest that covers the Agent's tools."""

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


class ActionSpec(BaseModel):
    type: Literal[ACTION_TYPES] = Field(  # type: ignore[valid-type]
        description="smtp_email sends an email; http_request calls a URL."
    )
    name: str = Field(
        pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$",
        description="The tool name the Agent calls: up to 64 letters, numbers and "
        "underscores, starting with a letter or underscore.",
    )
    description: str = Field(
        default="",
        max_length=ACTION_DESCRIPTION_MAX_LENGTH,
        description="When the Agent should use it.",
    )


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
    add_actions: list[ActionSpec] = Field(
        default_factory=list,
        description="Added turned off: the user enters credentials and the "
        "recipient or URL in the Agent's Configuration, then turns them on.",
    )
    remove_actions: list[int] = Field(
        default_factory=list,
        description="The action_id, from get_agent, of each action to delete.",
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
        return self
