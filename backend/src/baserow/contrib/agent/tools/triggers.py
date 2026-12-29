"""The triggers of an Agent: read, added and changed, whatever their type."""

from typing import Any

from django.core.exceptions import FieldDoesNotExist

from baserow.api.utils import validate_data
from baserow.contrib.agent.api.triggers.serializers import (
    CreateAgentTriggerSerializer,
    UpdateAgentTriggerSerializer,
)
from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.constants import AGENT_TRIGGER_TYPES_ENABLED
from baserow.contrib.agent.models import AgentTrigger
from baserow.contrib.agent.triggers.actions import (
    CreateAgentTriggerActionType,
    UpdateAgentTriggerActionType,
)
from baserow.contrib.agent.triggers.registries import agent_trigger_type_registry
from baserow.contrib.agent.triggers.service import AgentTriggerService
from baserow.core.action.registries import action_type_registry
from baserow.core.services.registries import service_type_registry
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError

from .formulas import to_readable_formula, to_stored_formula
from .options import get_trigger_fields
from .service_values import check_known_fields, get_changed_values, map_formulas
from .types import NewTrigger, TriggerChange

# The interval that runs by each day. A day is saved for every schedule.
_INTERVAL_BY_DAY = {"day_of_week": "WEEK", "day_of_month": "MONTH"}


def read_trigger(trigger: AgentTrigger) -> dict[str, Any]:
    """
    :param trigger: A trigger with its service.
    :return: The trigger as a client reads it, and can send it back. The day of a
        schedule that doesn't run by it is None. A type Agents don't offer, as in an
        export of a newer version, is read without its values.
    """

    service = trigger.service.specific
    service_type = service.get_type()
    is_offered = service_type.type in AGENT_TRIGGER_TYPES_ENABLED
    values = map_formulas(
        get_trigger_fields(service_type.type) if is_offered else {},
        service_type.get_serializer(service).data,
        lambda path, value: to_readable_formula(value),
    )
    return {
        "trigger_id": trigger.id,
        "type": service_type.type,
        "enabled": trigger.enabled,
        "name": trigger.name,
        "message": to_readable_formula(trigger.message),
        "on_overlap": trigger.on_overlap,
        "batch_size": trigger.batch_size,
        "may_ask_person": trigger.may_ask_person,
        "service": {
            name: value if _runs_by(name, values.get("interval")) else None
            for name, value in values.items()
        },
    }


def _runs_by(field_name: str, interval: str | None) -> bool:
    return _INTERVAL_BY_DAY.get(field_name, interval) == interval


def _get_sent_values(
    type_name: str, sent: dict[str, Any], interval: str | None
) -> dict[str, Any]:
    """
    :param type_name: The type of the trigger.
    :param sent: The service values a client sent.
    :param interval: The interval the trigger ends up with, if its type has one.
    :raises ToolInputError: When the type has no such field.
    :return: The values to save: without a day the schedule doesn't run by, and
        without a null the field can't hold, which leaves its value as it is.
    """

    check_known_fields(type_name, get_trigger_fields(type_name), sent)
    return {
        name: value
        for name, value in sent.items()
        if _runs_by(name, interval)
        and (value is not None or can_be_null(type_name, name))
    }


def can_be_null(type_name: str, field_name: str) -> bool:
    """
    :param type_name: The type of a trigger.
    :param field_name: A field of the type.
    :return: Whether null can be saved for it. A serializer can allow a null its
        column doesn't, so it only decides for a field that isn't a column.
    """

    model = service_type_registry.get(type_name).model_class
    try:
        return model._meta.get_field(field_name).null
    except FieldDoesNotExist:
        return get_trigger_fields(type_name)[field_name].allow_null


def _check_needed(type_name: str, empty: list[str]) -> None:
    trigger_type = agent_trigger_type_registry.get_for_service_type(type_name)
    missing = [name for name in trigger_type.needed_service_fields if name in empty]
    if missing:
        raise ToolInputError(f"A {type_name} trigger needs {', '.join(missing)}.")


def _check_day(service: dict[str, Any]) -> None:
    interval = service.get("interval")
    for day, needed_by in _INTERVAL_BY_DAY.items():
        if interval == needed_by and service.get(day) is None:
            raise ToolInputError(f"A {interval} schedule needs {day}.")


def get_trigger_changes(
    current: dict[str, Any], change: TriggerChange
) -> dict[str, Any]:
    """
    :param current: The trigger as `read_trigger` returns it now.
    :param change: The change a client sent.
    :raises ToolInputError: When a value can't be saved.
    :return: The values that differ, spelled as they would be read. Empty when the
        change changes nothing.
    """

    sent = change.model_dump(
        exclude_none=True, exclude={"trigger_id", "message", "service"}
    )
    changes = {name: value for name, value in sent.items() if value != current[name]}
    # A message that was read may be one that can't be stored any more.
    if change.message is not None and change.message != current["message"]:
        message = to_readable_formula(to_stored_formula(change.message))
        if message != current["message"]:
            changes["message"] = message
    if change.service:
        interval = change.service.get("interval", current["service"].get("interval"))
        values = _get_sent_values(current["type"], change.service, interval)
        _check_day({**current["service"], **values})
        service = get_changed_values(
            get_trigger_fields(current["type"]),
            current["service"],
            values,
            lambda path, value: to_readable_formula(to_stored_formula(value)),
        )
        _check_needed(
            current["type"], [name for name in service if service[name] is None]
        )
        if service:
            changes["service"] = service
    return changes


def _validate(
    serializer_class: type[CreateAgentTriggerSerializer | UpdateAgentTriggerSerializer],
    type_name: str | None,
    values: dict[str, Any],
    partial: bool = False,
) -> dict[str, Any]:
    """
    :param serializer_class: The serializer of the request.
    :param type_name: The type of the trigger.
    :param values: The values to save, with their formulas as they are stored.
    :param partial: Whether the values left out stay as they are.
    :raises RequestBodyValidationException: When a value is invalid.
    :return: The values the trigger actions take.
    """

    data = validate_data(
        serializer_class,
        values,
        partial=partial,
        return_validated=True,
        context={
            "application_type": AgentApplicationType,
            "service_type_name": type_name,
        },
    )
    service = data.pop("service", {})
    service.pop("type", None)
    return {**data, "service": service or None}


def _to_stored(type_name: str, values: dict[str, Any]) -> dict[str, Any]:
    """
    :param type_name: The type of the trigger.
    :param values: The values of a trigger as a client reads or sends them.
    :raises ToolInputError: When a formula can't be stored.
    :return: The same values, with each formula as it is stored.
    """

    stored = dict(values)
    if "message" in values:
        stored["message"] = to_stored_formula(values["message"])
    if "service" in values:
        stored["service"] = map_formulas(
            get_trigger_fields(type_name),
            values["service"],
            lambda path, value: to_stored_formula(value),
        )
    return stored


def _validate_changes(type_name: str, changes: dict[str, Any]) -> dict[str, Any]:
    """
    :param type_name: The type of the trigger.
    :param changes: What `get_trigger_changes` returned.
    :raises RequestBodyValidationException: When a value is invalid.
    :return: The values the trigger actions take.
    """

    return _validate(
        UpdateAgentTriggerSerializer, type_name, _to_stored(type_name, changes), True
    )


def add_trigger(ctx: ToolContext, agent_id: int, trigger: NewTrigger) -> None:
    """
    Add a trigger, turned off. A schedule without a timezone gets the caller's.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent to add it to.
    :param trigger: The trigger.
    :raises ToolInputError: When it lacks what its type needs, or has a field its
        type doesn't.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    fields = get_trigger_fields(trigger.type)
    service = _get_sent_values(
        trigger.type, trigger.service, trigger.service.get("interval")
    )
    _check_needed(trigger.type, [n for n in fields if service.get(n) is None])
    _check_day(service)
    if "timezone" in fields:
        service.setdefault("timezone", ctx.timezone or "UTC")
    values = trigger.model_dump(exclude_none=True, exclude={"service"})
    data = _validate(
        CreateAgentTriggerSerializer,
        trigger.type,
        _to_stored(trigger.type, {**values, "service": service}),
    )
    action_type_registry.get_by_type(CreateAgentTriggerActionType).do(
        ctx.user, agent_id, data.pop("type"), **{**data, "enabled": False}
    )


def change_trigger(
    ctx: ToolContext, agent_id: int, trigger_id: int, changes: dict[str, Any]
) -> None:
    """
    Save the changes of a trigger and turn it off.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent of the trigger.
    :param trigger_id: The trigger.
    :param changes: What `get_trigger_changes` returned, not empty.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    trigger = AgentTriggerService().get_trigger(ctx.user, agent_id, trigger_id)
    type_name = trigger.service.get_type().type
    data = _validate_changes(type_name, changes)
    action_type_registry.get_by_type(UpdateAgentTriggerActionType).do(
        ctx.user, agent_id, trigger_id, **{**data, "enabled": False}
    )
