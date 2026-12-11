from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models.signals import pre_delete

from baserow.contrib.builder.elements.models import Element, FormElement
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.preview import BuilderPreviewActor
from baserow.contrib.builder.workflow_actions.models import (
    BuilderWorkflowAction,
    BuilderWorkflowServiceAction,
    EventTypes,
)
from baserow.contrib.builder.workflow_actions.signals import (
    builder_workflow_action_dispatched,
)
from baserow.contrib.builder.workflow_actions.telemetry import (
    record_builder_workflow_action_dispatched,
)
from baserow.core.posthog import capture_application_event
from baserow.core.services.deferred_deletion import (
    defer_service_deletion,
    is_service_deletion_deferred,
)
from baserow.core.services.models import Service


def before_permanently_deleted(sender, instance, **kwargs):
    """
    Delete the service related to the action.
    """

    if not issubclass(instance.specific_class, BuilderWorkflowServiceAction):
        return

    if is_service_deletion_deferred():
        defer_service_deletion(instance.specific.service_id)
        return

    service_id = instance.specific.service_id

    def delete_service_after_commit():
        # The action is also deleted by cascade when its service is deleted, for
        # example by `DomainHandler.delete_published_builder`. The service is
        # already gone then, and this costs a single empty query.
        Service.objects_and_trash.filter(id=service_id).delete()

    transaction.on_commit(delete_service_after_commit)


def connect_to_builder_workflow_action_pre_delete_signal():
    pre_delete.connect(before_permanently_deleted, BuilderWorkflowAction)


def _form_fields(form: Element) -> dict:
    """
    The form inputs of a form, as a count and their types. Never what was
    entered in them.

    :param form: The element whose submit event ran the action.
    """

    descendant_ids = form.page.get_graph().collect_descendant_ids(form.id)
    content_type_ids = Element.objects.filter(id__in=descendant_ids).values_list(
        "content_type_id", flat=True
    )
    models = [
        ContentType.objects.get_for_id(content_type_id).model_class()
        for content_type_id in content_type_ids
    ]
    types = [
        element_type_registry.get_by_model(model).type
        for model in models
        if issubclass(model, FormElement)
    ]
    return {"form_field_count": len(types), "form_field_types": sorted(set(types))}


def capture_builder_workflow_action_dispatched(
    sender, user, workflow_action, outcome, duration_ms, **kwargs
):
    """
    One PostHog event per dispatch. The editor's own dispatches, in the editor or
    the preview of their draft, are captured as them. A published-site visitor is
    never captured as a person, and nothing here may name what the page sent or what the action
    returned.
    """

    if not settings.POSTHOG_ENABLED:
        return

    page = workflow_action.page
    builder = page.builder
    is_published = builder.workspace_id is None
    if is_published:
        # The editor's builder, so that the event reads like the editor's.
        builder = builder.get_type().get_draft_application(builder)
    event = BuilderWorkflowAction.get_event_type(workflow_action.event)
    service = getattr(workflow_action, "service", None)
    properties = {
        "builder_id": builder.id,
        # The ids of a published copy's pages match nothing in the editor.
        "page_id": None if is_published else page.id,
        "workflow_action_type": workflow_action.get_type().type,
        "service_type": service.get_type().type if service else None,
        "event": event,
        "is_published": is_published,
        "outcome": str(outcome),
        "duration_ms": round(duration_ms),
    }
    if event == EventTypes.SUBMIT and workflow_action.element_id:
        properties.update(_form_fields(workflow_action.element))

    if isinstance(user, BuilderPreviewActor):
        # The editor who opened the preview of their draft.
        user = get_user_model().objects.filter(id=user.issued_by_user_id).first()

    capture_application_event(
        builder, user, "builder_workflow_action_dispatched", properties
    )


def connect_to_builder_workflow_action_signals():
    builder_workflow_action_dispatched.connect(
        capture_builder_workflow_action_dispatched
    )
    builder_workflow_action_dispatched.connect(
        record_builder_workflow_action_dispatched
    )
