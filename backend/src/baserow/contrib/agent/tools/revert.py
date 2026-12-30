"""What a change to an Agent turned off or dropped, and the setup that reverts it."""

from collections.abc import Iterable
from typing import Any

from .setup import CONFIGURATION_FIELDS, changes_data, quote_name
from .triggers import can_be_null
from .types import AgentSetup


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
        its type. Its switches aren't in it: only a person sets them.
    """

    left_out = (id_field, "enabled", "ask_first", "service")
    changed = {
        name: value
        for name, value in old.items()
        if name not in left_out and value != new[name]
    }
    service = {
        name: value
        for name, value in old.get("service", {}).items()
        if value != new["service"][name]
    }
    return {**changed, "service": service} if service else changed


def _get_lost_values(old: dict[str, Any], changed: dict[str, Any]) -> list[str]:
    """
    :param old: The item before the change.
    :param changed: The old value of each field that reads differently now.
    :return: The names of the old values a tool can't put back, as they were empty.
    """

    lost = [n for n, value in changed.items() if n != "service" and value is None]
    return lost + [
        name
        for name, value in changed.get("service", {}).items()
        if value is None and not can_be_null(old["type"], name)
    ]


def _without(changed: dict[str, Any], names: Iterable[str]) -> dict[str, Any]:
    """
    :param changed: The old value of each field that changed.
    :param names: The fields to leave out, also of the item's type.
    :return: The others.
    """

    kept = {name: value for name, value in changed.items() if name not in names}
    service = {n: v for n, v in kept.pop("service", {}).items() if n not in names}
    return {**kept, "service": service} if service else kept


def get_items_revert(
    kind: str,
    previous: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[str]]:
    """
    :param kind: What the items are, such as `trigger`.
    :param previous: The Agent's items of that kind before the change.
    :param after: The same items after it.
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
        lost = _get_lost_values(old, values)
        values = _without(values, lost)
        stays += [
            f"the old {name} of the {kind} {quote_name(item)}: it was empty"
            for name in lost
        ]
        if values:
            changed.append({id_field: item[id_field], **values})
        if item in turned_off:
            stays.append(
                f"the {kind} {quote_name(item)} stays turned off: the user turns it "
                "on in the Agent's Configuration"
            )
    revert = {f"remove_{kind}s": added, f"update_{kind}s": changed}
    return {name: value for name, value in revert.items() if value}, stays


def get_revert(
    previous: dict[str, Any] | None, after: dict[str, Any], setup: AgentSetup
) -> dict[str, Any]:
    """
    :param previous: The Agent's setup before the change, or None for a new Agent.
    :param after: The Agent's setup after the change.
    :param setup: The change that was applied.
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
    for kind in ("trigger", "action"):
        items, items_stay = get_items_revert(
            kind, previous[f"{kind}s"], after[f"{kind}s"]
        )
        change |= items
        stays += items_stay
    return {"setup": change, "cannot_undo": stays}
