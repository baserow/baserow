from baserow.contrib.integrations.local_baserow.service_filters.exceptions import (
    ServiceFilterTargetDoesNotExist,
    ServiceFilterTargetNotSupported,
)
from baserow.contrib.integrations.local_baserow.service_filters.handler import (
    resolve_service_filter_target,
)
from baserow.core.exceptions import PermissionException

from .exceptions import EditorGenerationFailed
from .types import UIContext

EDITOR_ACCESS_ERRORS = (
    PermissionException,
    ServiceFilterTargetDoesNotExist,
    ServiceFilterTargetNotSupported,
    EditorGenerationFailed,
)


def _named(obj):
    return {"id": obj.pk, "name": obj.name}


def resolve_editor_location(ctx, action, target):
    """Read the saved resource through the acting user's current workspace permissions."""

    location = {"workspace": _named(ctx.workspace)}
    if action in ("draft_service_filters", "update_service_filters"):
        service = resolve_service_filter_target(
            ctx,
            target["kind"],
            target["id"],
            for_update=False,
            table_id=target.get("table_id"),
        )
        owner = service.owner
        if service.kind == "builder_data_source":
            location.update(
                application=_named(owner.page.builder), page=_named(owner.page)
            )
        elif service.kind == "automation_node":
            location.update(
                automation=_named(owner.workflow.automation),
                workflow=_named(owner.workflow),
            )
        elif service.kind == "dashboard_data_source":
            location["dashboard"] = _named(owner.dashboard)
        return location, service.name
    if action == "generate_runtime_formula":
        return location, ctx.workspace.name
    raise EditorGenerationFailed()


def resume_editor_chat(ctx, chat, ui_context):
    """Use the original target even when history is opened from another screen."""

    saved = chat.editor_context
    target = dict(saved["target"])
    live, _ = resolve_editor_location(ctx, saved["action"], target)
    return UIContext(
        user=ui_context.user,
        timezone=ui_context.timezone,
        editor={
            "action": saved["action"],
            "target": target,
            "label": saved["label"],
        },
        **live,
    )
