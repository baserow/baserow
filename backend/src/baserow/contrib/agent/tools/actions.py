"""The actions of an Agent: read, added and changed, whatever their type."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from rest_framework.exceptions import ValidationError

from baserow.api.exceptions import RequestBodyValidationException
from baserow.api.utils import validate_data
from baserow.contrib.agent.action_tools.actions import (
    CreateAgentActionActionType,
    UpdateAgentActionActionType,
)
from baserow.contrib.agent.action_tools.handler import AgentActionHandler
from baserow.contrib.agent.action_tools.inputs import AgentActionInput
from baserow.contrib.agent.action_tools.registries import (
    AgentActionType,
    agent_action_type_registry,
)
from baserow.contrib.agent.action_tools.service import AgentActionService
from baserow.contrib.agent.api.action_tools.serializers import (
    ActionFormulaContextType,
    CreateAgentActionSerializer,
    UpdateAgentActionSerializer,
)
from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.models import AgentAction
from baserow.core.action.registries import action_type_registry
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW, BaserowFormulaObject
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError

from .formulas import to_readable_formula, to_stored_formula
from .options import get_action_fields
from .service_values import (
    Fields,
    check_known_fields,
    get_changed_values,
    map_formulas,
    to_stored_values,
)
from .table_values import TABLE_LISTS, check_table_values
from .types import ActionChange, ActionInput, NewAction

# What the serializers call the lists that are only saved on a service with a table.
_SAVED_LISTS = (
    "service_filters",
    "service_filter_groups",
    "service_sorts",
    "field_mappings",
)


def read_action(action: AgentAction, missing: dict[str, str]) -> dict[str, Any]:
    """
    :param action: An action with its agent, workspace and specific service.
    :param missing: Its configuration errors, by field.
    :return: The action as a client reads it, and can send it back. What may be a
        credential is hidden.
    """

    action_type = agent_action_type_registry.get(action.get_type_name())
    service = action.service.specific
    names = {item["id"]: item["name"] for item in action.inputs}
    hidden = action_type.get_hidden_values(action)
    return {
        "action_id": action.id,
        "type": action_type.type,
        "enabled": action.enabled,
        "ask_first": action.ask_first,
        "name": action.name,
        "description": action.description,
        "inputs": [
            {name: value for name, value in item.items() if name != "id"}
            for item in action.inputs
        ],
        "integration_id": service.integration_id,
        "service": map_formulas(
            get_action_fields(action_type.type),
            action_type.service_type.get_serializer(service).data,
            lambda path, value: hidden.get(path) or to_readable_formula(value, names),
        ),
        "missing": missing,
    }


def _check_integration(type_name: str, integration_id: int | None) -> None:
    if (
        integration_id is not None
        and agent_action_type_registry.get(type_name).acts_as_run_identity
    ):
        raise ToolInputError(
            f"A {type_name} action takes no integration_id: it acts as the Agent's "
            "identity."
        )


def _is_raw_text(path: str) -> bool:
    return path.startswith("filters.")


def _get_sent_values(
    type_name: str,
    fields: Fields,
    current: dict[str, Any],
    sent: dict[str, Any],
    input_names: list[str],
) -> dict[str, Any]:
    """
    :param type_name: The type of the action.
    :param fields: The fields of the type.
    :param current: The service's values as they are read now.
    :param sent: The values a client sent.
    :param input_names: The inputs the action ends up with.
    :raises ToolInputError: When a value has no field, or can't be read or stored.
    :return: The values that differ, spelled as they would be read. A null leaves a
        field that can't be empty as it is.
    """

    check_known_fields(type_name, fields, sent)
    names = {name: name for name in input_names}
    try:
        return get_changed_values(
            fields,
            current,
            {
                name: value
                for name, value in sent.items()
                if value is not None or fields[name].allow_null
            },
            lambda path, value: to_readable_formula(
                to_stored_formula(value, names, _is_raw_text(path)), names
            ),
        )
    except ValidationError as exc:
        gone = [
            path
            for path, errors in exc.detail.items()
            if "does_not_exist" in str(exc.get_codes()[path])
        ]
        if not gone:
            raise
        raise ToolInputError(
            f"{', '.join(gone)} names a field that doesn't exist. Send an existing "
            "field of the table."
        ) from exc


def _changes_table(before: dict[str, Any], changed: dict[str, Any]) -> bool:
    return "table_id" in changed and str(changed["table_id"]) != str(
        before.get("table_id")
    )


def _without_table_lists(values: dict[str, Any]) -> dict[str, Any]:
    """
    :param values: The values of a service that moves to another table.
    :return: The same values without the rows that belong to the old one.
    """

    return {
        name: [] if name in TABLE_LISTS else value for name, value in values.items()
    }


def get_action_changes(current: dict[str, Any], change: ActionChange) -> dict[str, Any]:
    """
    :param current: The action as `read_action` returns it now.
    :param change: The change a client sent.
    :raises ToolInputError: When a value can't be saved.
    :return: The values that differ, spelled as they would be read. Empty when the
        change changes nothing.
    """

    sent = change.model_dump(exclude_none=True, exclude={"action_id", "service"})
    changes = {name: value for name, value in sent.items() if value != current[name]}
    _check_integration(current["type"], change.integration_id)
    if change.service:
        before = current["service"]
        if _changes_table(before, change.service):
            before = _without_table_lists(before)
        service = _get_sent_values(
            current["type"],
            get_action_fields(current["type"]),
            before,
            change.service,
            [item["name"] for item in changes.get("inputs", current["inputs"])],
        )
        if service:
            changes["service"] = service
    return changes


def _with_ids(
    inputs: list[dict[str, Any]] | None, before: list[AgentActionInput]
) -> list[AgentActionInput]:
    """
    :param inputs: The inputs a client wants, or None to keep them as they are.
    :param before: The stored inputs.
    :return: The inputs to store: one that keeps its name keeps its ID, which is what
        formulas read it by.
    """

    if inputs is None:
        return before
    ids = {item["name"]: item["id"] for item in before}
    return [{"id": ids.get(i["name"]) or str(uuid4()), **i} for i in inputs]


def _find_input(value: Any, inputs: list[AgentActionInput]) -> str | None:
    """
    :param value: A stored formula.
    :param inputs: Some inputs.
    :return: The name of the first of them the formula reads.
    """

    formula = BaserowFormulaObject.to_formula(value)
    if formula["mode"] == BASEROW_FORMULA_MODE_RAW:
        return None
    return next((i["name"] for i in inputs if i["id"] in formula["formula"]), None)


def _check_removed_inputs(
    fields: Fields, service: dict[str, Any], removed: list[AgentActionInput]
) -> None:
    """
    :param fields: The fields of the type.
    :param service: The values the service ends up with, as they are stored.
    :param removed: The inputs the action no longer has.
    :raises ToolInputError: When a formula still reads one of them.
    """

    read = {}

    def note(path: str, value: Any) -> Any:
        if name := _find_input(value, removed):
            read[path] = name
        return value

    map_formulas(fields, service, note)
    if read:
        listed = ", ".join(f"{name} by {path}" for path, name in read.items())
        raise ToolInputError(
            f"Not applied. An input that is removed is still read: {listed}.",
            hint="An input with another name is another input. Send the fields that "
            "read it in service in the same call, or keep the input.",
        )


def _validate(
    serializer_class: type[CreateAgentActionSerializer | UpdateAgentActionSerializer],
    action_type: AgentActionType,
    values: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    :param serializer_class: The serializer of the request.
    :param action_type: The type of the action.
    :param values: The values to save, with their formulas as they are stored.
    :raises RequestBodyValidationException: When a value is invalid.
    :return: The values the action's action types take, without its service, and the
        service's.
    """

    data = validate_data(
        serializer_class,
        values,
        partial=serializer_class is UpdateAgentActionSerializer,
        return_validated=True,
        context={
            "application_type": ActionFormulaContextType,
            "service_type_name": action_type.service_type.type,
        },
    )
    service = data.pop("service", {})
    service.pop("type", None)
    return data, service


def _split_lists(service: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    :param service: The validated values of a service.
    :return: The values without the lists that point at its table's fields, and those
        lists. Core only saves all of them on a service that has the table already.
    """

    lists = {name: value for name, value in service.items() if name in _SAVED_LISTS}
    return {n: v for n, v in service.items() if n not in lists}, lists


def _update(ctx: ToolContext, agent_id: int, action_id: int, **values: Any) -> None:
    action_type_registry.get_by_type(UpdateAgentActionActionType).do(
        ctx.user, agent_id, action_id, **values
    )


def _refuse_other_address() -> ToolInputError:
    return ToolInputError(
        "Not applied. The request could go to another address with values that are "
        "hidden from you, such as an API key.",
        hint="While one stays, the address, the type of an input it reads and the "
        "integration can't change. A header such as Host can't be added next to one, "
        "nor next to an integration's key. Send new values for every hidden one in the "
        "same call, or the user makes this change in the Agent's Configuration.",
    )


def _changes_address(
    action_type: AgentActionType, action: AgentAction, changes: dict[str, Any]
) -> bool:
    """
    :param action_type: The type of the action.
    :param action: The action before the change.
    :param changes: What `get_action_changes` returned.
    :return: Whether its calls could go somewhere else, or an input could take them
        there: a text can hold "../", which a number can't.
    """

    fields = action_type.destination_fields
    types = {item["name"]: item["type"] for item in changes.get("inputs", [])}
    retyped = [
        item
        for item in action.inputs
        if types.get(item["name"], item["type"]) != item["type"]
    ]
    service = action.service.specific
    return (
        "integration_id" in changes
        or not changes.get("service", {}).keys().isdisjoint(fields)
        or any(_find_input(getattr(service, field), retyped) for field in fields)
    )


def _adds_routing_header(
    action_type: AgentActionType,
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> bool:
    """
    :param action_type: The type of the action.
    :param before: The headers the calls had next to the same credentials.
    :param after: The headers they get.
    :return: Whether a new one can make a proxy pass the calls on to another site.
    """

    return any(
        row["key"].strip().lower().replace("_", "-") in action_type.routing_headers
        for row in after
        if row not in before
    )


def _finish(
    ctx: ToolContext,
    agent_id: int,
    action_id: int,
    enabled: bool,
    integration_id: int | None,
) -> None:
    """
    Turn a saved action on or off: on only when nothing is missing.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent of the action.
    :param action_id: The action.
    :param enabled: Whether the client wants it on.
    :param integration_id: The integration the client asked for, if any.
    :raises ToolInputError: When the action didn't get that integration.
    """

    action = AgentActionService().get_action(ctx.user, agent_id, action_id)
    if integration_id is not None and action.service.integration_id != integration_id:
        raise ToolInputError(
            f"Not applied. The action doesn't use the integration {integration_id} "
            "with these values.",
            hint="Another value of its service makes it work without one, such as "
            "use_instance_smtp_settings.",
        )
    enabled = enabled and not AgentActionHandler().get_configuration_errors(action)
    if enabled != action.enabled:
        _update(ctx, agent_id, action_id, enabled=enabled)


def add_action(ctx: ToolContext, agent_id: int, new: NewAction) -> None:
    """
    Add an action that starts as its type's starter. It is on when that was asked and
    nothing is missing, and asks first when it changes data.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent to add it to.
    :param new: The action.
    :raises ToolInputError: When it has a field its type doesn't, a value that can't
        be used, or a header that sends the integration's key to another site.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    fields = get_action_fields(new.type)
    _check_integration(new.type, new.integration_id)
    action_type = agent_action_type_registry.get(new.type)
    # Read once: each time, the inputs get new IDs.
    starter = action_type.get_defaults()
    sent_inputs = None if new.inputs is None else _dump_inputs(new.inputs)
    inputs = _with_ids(sent_inputs, starter["inputs"])
    input_ids = {item["name"]: item["id"] for item in inputs}
    kept_ids = set(input_ids.values())
    dropped = [item for item in starter["inputs"] if item["id"] not in kept_ids]
    started = map_formulas(
        fields,
        starter["service"],
        lambda path, value: (
            BaserowFormulaObject.create() if _find_input(value, dropped) else value
        ),
    )
    blank = {name: [] for name in TABLE_LISTS if name in fields}
    changed = to_stored_values(
        fields,
        _get_sent_values(new.type, fields, blank, new.service, list(input_ids)),
        blank,
        blank,
        _to_stored_with(input_ids),
    )
    check_table_values(ctx, action_type.service_type, blank, changed)
    values, service = _validate(
        CreateAgentActionSerializer,
        action_type,
        {
            "type": new.type,
            "name": new.name,
            "description": starter["description"]
            if new.description is None
            else new.description,
            "inputs": inputs,
            "service": {
                **started,
                **changed,
                **_get_integration_value(new.integration_id),
            },
        },
    )
    if new.integration_id is not None and _adds_routing_header(
        action_type, [], service.get("headers", [])
    ):
        raise _refuse_other_address()
    service, lists = _split_lists(service)
    action = action_type_registry.get_by_type(CreateAgentActionActionType).do(
        ctx.user,
        agent_id,
        values.pop("type"),
        service=service,
        **{**values, "enabled": False},
    )
    if lists:
        _update(ctx, agent_id, action.id, service=lists)
    _finish(ctx, agent_id, action.id, new.enabled, new.integration_id)


def _dump_inputs(inputs: list[ActionInput]) -> list[dict[str, Any]]:
    return [item.model_dump() for item in inputs]


def _get_integration_value(integration_id: int | None) -> dict[str, int]:
    return {} if integration_id is None else {"integration_id": integration_id}


def _to_stored_with(input_ids: dict[str, str]) -> Callable[[str, Any], Any]:
    """
    :param input_ids: The ID of each input of the action, by name.
    :return: Gives the formula to store, given its path and readable value.
    """

    return lambda path, value: to_stored_formula(value, input_ids, _is_raw_text(path))


def change_action(
    ctx: ToolContext, agent_id: int, current: dict[str, Any], changes: dict[str, Any]
) -> None:
    """
    Save the changes of an action. One that changes data asks first again, and one
    that misses something is turned off.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent of the action.
    :param current: The action as `read_action` returns it now.
    :param changes: What `get_action_changes` returned, not empty.
    :raises ToolInputError: When a value can't be used, or a hidden one would be sent
        to another address.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    action_id = current["action_id"]
    action = AgentActionService().get_action(ctx.user, agent_id, action_id)
    action_type = agent_action_type_registry.get(current["type"])
    sent = changes.get("service", {})
    keeps_hidden = _keeps_hidden_value(current["service"], sent)
    if keeps_hidden and _changes_address(action_type, action, changes):
        raise _refuse_other_address()
    headers = current["service"].get("headers", [])
    changes_key = "integration_id" in changes
    if (keeps_hidden or changes_key or action.service.integration_id) and (
        _adds_routing_header(
            action_type, [] if changes_key else headers, sent.get("headers", headers)
        )
    ):
        raise _refuse_other_address()

    inputs = _with_ids(changes.get("inputs"), action.inputs)
    service = _get_service_to_save(ctx, action_type, action, current, changes, inputs)
    values = {n: v for n, v in changes.items() if n in ("name", "description")}
    if "inputs" in changes:
        values["inputs"] = inputs
    if action_type.changes_data:
        values["ask_first"] = True
    if service:
        values["service"] = service
    try:
        values, service = _validate(UpdateAgentActionSerializer, action_type, values)
    except RequestBodyValidationException as exc:
        raise _without_hidden_values(exc, sent) from None
    lists = {}
    if _changes_table(current["service"], sent):
        service, lists = _split_lists(service)
    _update(ctx, agent_id, action_id, service=service or None, **values)
    if lists:
        _update(ctx, agent_id, action_id, service=lists)
    _finish(
        ctx,
        agent_id,
        action_id,
        changes.get("enabled", action.enabled),
        changes.get("integration_id"),
    )


def _get_hidden_fields(service: dict[str, Any]) -> set[str]:
    return {name for name, value in service.items() if HIDDEN_VALUE in str(value)}


def _keeps_hidden_value(service: dict[str, Any], sent: dict[str, Any]) -> bool:
    """
    :param service: The values of a service, as they are read before a change.
    :param sent: The ones the change sets.
    :return: Whether the service still has a value the client can't read after it.
    """

    return bool(_get_hidden_fields(service) - sent.keys() or _get_hidden_fields(sent))


def _without_hidden_values(
    exc: RequestBodyValidationException, sent: dict[str, Any]
) -> RequestBodyValidationException:
    """
    :param exc: Why the values can't be saved, which can quote them.
    :param sent: The values of the service a client sent.
    :return: The same error, with only the path of a value that is hidden.
    """

    detail = exc.detail["detail"]
    errors = detail.get("service", {})
    kept = _get_hidden_fields(sent)
    for name in (n for n in kept if isinstance(errors.get(n), list)):
        for row, row_errors in zip(sent[name], errors[name]):
            if HIDDEN_VALUE in str(row):
                row_errors.update(
                    dict.fromkeys(row_errors, "The hidden value stored here is invalid")
                )
    return RequestBodyValidationException(detail)


def _get_service_to_save(
    ctx: ToolContext,
    action_type: AgentActionType,
    action: AgentAction,
    current: dict[str, Any],
    changes: dict[str, Any],
    inputs: list[AgentActionInput],
) -> dict[str, Any]:
    """
    :param ctx: The user and workspace the tool acts for.
    :param action_type: The type of the action.
    :param action: The action before the change.
    :param current: The same action as `read_action` returns it.
    :param changes: What `get_action_changes` returned.
    :param inputs: The inputs the action ends up with, as they are stored.
    :raises ToolInputError: When a value doesn't fit the inputs or the table.
    :return: The values of the service to save, as they are stored. The lists of a
        table it leaves are emptied.
    """

    fields = get_action_fields(action_type.type)
    service = action.service.specific
    before = current["service"]
    stored = map_formulas(
        fields,
        action_type.service_type.get_serializer(service).data,
        lambda path, value: value,
    )
    changed = changes.get("service", {})
    emptied = {}
    if _changes_table(before, changed):
        before, stored = _without_table_lists(before), _without_table_lists(stored)
        emptied = {name: [] for name in TABLE_LISTS if name in fields}
        # Core forgets the field with its table.
        if "field_id" in fields:
            stored["field_id"] = None
    input_ids = {item["name"]: item["id"] for item in inputs}
    values = to_stored_values(
        fields, changed, before, stored, _to_stored_with(input_ids)
    )
    kept_ids = set(input_ids.values())
    removed = [item for item in action.inputs if item["id"] not in kept_ids]
    _check_removed_inputs(fields, {**stored, **values}, removed)
    check_table_values(ctx, action_type.service_type, stored, values)
    if values:
        values = {**emptied, **values}
    return {**values, **_get_integration_value(changes.get("integration_id"))}
