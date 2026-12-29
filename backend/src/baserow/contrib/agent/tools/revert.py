"""What a change to an Agent turned off or dropped, and the setup that reverts it."""

from collections.abc import Iterable
from typing import Any

from baserow.contrib.agent.constants import HIDDEN_VALUE

from .connected_apps import get_tools_revert
from .options import get_action_fields
from .setup import CONFIGURATION_FIELDS, CheckedSetup, changes_data, quote_name
from .triggers import can_be_null
from .types import AgentSetup

_CAN_BE_NULL = {
    "trigger": can_be_null,
    "action": lambda type_name, field: get_action_fields(type_name)[field].allow_null,
}
# What the fields of an item's type are read under: a channel has values.
_TYPE_VALUES = ("service", "values")
# What an item is read with and a change to it doesn't send back.
_ONLY_READ = (
    "enabled",
    "ask_first",
    "missing",
    "available",
    "has_password",
)


def get_turned_off(
    previous: list[dict[str, Any]], after: list[dict[str, Any]], id_field: str
) -> list[dict[str, Any]]:
    """
    :param previous: The Agent's items of one kind before the change.
    :param after: The same items after it.
    :param id_field: The field that holds the ID of an item.
    :return: The items after the change that it turned off.
    """

    on_before = {item[id_field] for item in previous if item["enabled"]}
    return [i for i in after if i[id_field] in on_before and not i["enabled"]]


def _get_changed_from(
    old: dict[str, Any], new: dict[str, Any], id_field: str
) -> dict[str, Any]:
    """
    :param old: An item before the change.
    :param new: The same item after it.
    :param id_field: The field that holds its ID.
    :return: The old value of each field that changed, one by one for the fields of
        its type. Its switches aren't in it, nor what only tells about it.
    """

    left_out = (id_field, *_ONLY_READ, *_TYPE_VALUES)
    changed = {
        name: value
        for name, value in old.items()
        if name not in left_out and value != new[name]
    }
    for part in _TYPE_VALUES:
        values = {
            name: value
            for name, value in old.get(part, {}).items()
            if value != new[part][name]
        }
        if values:
            changed[part] = values
    return changed


def _get_lost_values(
    kind: str, old: dict[str, Any], sent: dict[str, Any], changed: dict[str, Any]
) -> dict[str, str]:
    """
    :param kind: What the item is, such as `trigger`.
    :param old: The item before the change.
    :param sent: The values of its type the change set.
    :param changed: The old value of each field that reads differently now.
    :return: Why a tool can't put each of these old values back, by name.
    """

    lost = {
        name: "it was empty"
        for name, value in changed.items()
        if name not in _TYPE_VALUES and value is None
    }
    can_be_null = _CAN_BE_NULL.get(kind)
    for name, value in old.get("service", {}).items():
        if name in sent and HIDDEN_VALUE in str(value):
            lost[name] = "a tool can't read its hidden value"
        elif (
            value is None
            and name in changed.get("service", {})
            and not can_be_null(old["type"], name)
        ):
            lost[name] = "it was empty"
    return lost


def _without(changed: dict[str, Any], names: Iterable[str]) -> dict[str, Any]:
    """
    :param changed: The old value of each field that changed.
    :param names: The fields to leave out, also of the item's type.
    :return: The others.
    """

    kept = {name: value for name, value in changed.items() if name not in names}
    for part in _TYPE_VALUES:
        if part in kept:
            kept[part] = {n: v for n, v in kept[part].items() if n not in names}
            if not kept[part]:
                del kept[part]
    return kept


def get_items_revert(
    kind: str,
    previous: list[dict[str, Any]],
    after: list[dict[str, Any]],
    changes: dict[int, dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """
    :param kind: What the items are, such as `trigger`.
    :param previous: The Agent's items of that kind before the change.
    :param after: The same items after it.
    :param changes: The values the change set, by the ID of the item.
    :return: The part of a setup that puts the items back, and in plain words what
        stays.
    """

    id_field = f"{kind}_id"
    before = {item[id_field]: item for item in previous}
    kept = {item[id_field] for item in after}
    turned_off = get_turned_off(previous, after, id_field)
    added, changed = [], []
    stays = [
        f"the {kind} {quote_name(item)} stays deleted: the user restores it from "
        "the trash" + (", and it comes back turned off" if item["enabled"] else "")
        for item in previous
        if item[id_field] not in kept
    ]
    for item in after:
        old = before.get(item[id_field])
        if old is None:
            added.append(item[id_field])
            continue
        values = _get_changed_from(old, item, id_field)
        sent = changes.get(item[id_field], {}).get("service", {})
        lost = _get_lost_values(kind, old, sent, values)
        values = _without(values, lost)
        # A tool turns actions back on, and never a trigger or a channel.
        if kind == "action" and old["enabled"] != item["enabled"]:
            values["enabled"] = old["enabled"]
        stays += [
            f"the old {name} of the {kind} {quote_name(item)}: {why}"
            for name, why in lost.items()
        ]
        if values:
            changed.append({id_field: item[id_field], **values})
        if item in turned_off and "enabled" not in values:
            stays.append(
                f"the {kind} {quote_name(item)} stays turned off: the user turns it "
                "on in the Agent's Configuration"
            )
        if item.get("ask_first") and not old.get("ask_first"):
            stays.append(
                f"the {kind} {quote_name(item)} asks first now: the user turns that "
                "off in the Agent's Configuration"
            )
    revert = {f"remove_{kind}s": added, f"update_{kind}s": changed}
    return {name: value for name, value in revert.items() if value}, stays


def get_revert(
    previous: dict[str, Any] | None,
    after: dict[str, Any],
    setup: AgentSetup,
    checked: CheckedSetup,
) -> dict[str, Any]:
    """
    :param previous: The Agent's setup before the change, or None for a new Agent.
    :param after: The Agent's setup after the change.
    :param setup: The change that was applied.
    :param checked: What the change came down to, from check_setup.
    :return: The change that puts the old values back, in the form apply_agent_setup
        takes, and in plain words what stays. That tool may still refuse an old value,
        such as a table that was deleted meanwhile.
    """

    stays = []
    if setup.new_identity:
        stays.append(f'the identity "{setup.new_identity.name}" stays in the workspace')
    if previous is None:
        stays.append(
            f'the Agent "{after["name"]}" itself: the user can delete it from the '
            "sidebar"
        )
        return {"setup": {}, "cannot_undo": stays}

    change = {}
    for field in ("name", *CONFIGURATION_FIELDS):
        if previous[field] == after[field]:
            continue
        # Taking an Agent's model away would stop it from replying.
        if field in ("provider_type", "model_identifier") and not previous[field]:
            stays.append(f"the Agent keeps its {field}")
            continue
        if field == "web_fetch_enabled" and previous[field]:
            stays.append(
                "web fetch stays off: the user turns it on in the Agent's Configuration"
            )
            continue
        change[field] = "" if previous[field] is None else previous[field]
    granted = [n for n in after["allowed_tools"] if n not in previous["allowed_tools"]]
    revoked = [n for n in previous["allowed_tools"] if n not in after["allowed_tools"]]
    if granted:
        change["revoke_tools"] = granted
    if revoked:
        change["grant_tools"] = revoked
        stays += [
            f"{name} asks first now: the user turns that off in the Agent's "
            "Configuration"
            for name in revoked
            if changes_data(name) and name not in previous["ask_first_tools"]
        ]
    if previous["run_as"] != after["run_as"]:
        if previous["run_as"]:
            change["run_as_identity_id"] = previous["run_as"]["identity_id"]
        else:
            stays.append(f'the Agent keeps running as "{after["run_as"]["name"]}"')
    for kind, changes in (
        ("trigger", checked.trigger_changes),
        ("action", checked.action_changes),
        ("channel", checked.channel_changes),
    ):
        items, items_stay = get_items_revert(
            kind, previous[f"{kind}s"], after[f"{kind}s"], changes
        )
        change |= items
        stays += items_stay
    if "update_actions" in change:
        # Last change first, so a name is free before its old action takes it back.
        order = {key: i for i, key in enumerate(checked.action_changes)}
        change["update_actions"].sort(
            key=lambda action: order.get(action["action_id"], -1), reverse=True
        )
    tools, tools_stay = get_tools_revert(
        previous["connected_apps"], after["connected_apps"]
    )
    if tools:
        change["connected_tools"] = tools
    stays += tools_stay
    return {"setup": change, "cannot_undo": stays}
