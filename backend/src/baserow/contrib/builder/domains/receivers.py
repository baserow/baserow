from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models.signals import pre_delete

from baserow.contrib.builder.data_sources.models import DataSource
from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.contrib.builder.domains.models import Domain
from baserow.contrib.builder.domains.signals import domain_created, domain_published
from baserow.contrib.builder.domains.types import PublishOutcome
from baserow.contrib.builder.elements.models import Element
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.pages.models import Page
from baserow.contrib.builder.workflow_actions.models import BuilderWorkflowAction
from baserow.contrib.builder.workflow_actions.registries import (
    builder_workflow_action_type_registry,
)
from baserow.core.posthog import capture_application_event
from baserow.core.user_sources.models import UserSource


def before_domain_permanently_deleted(sender, instance, **kwargs):
    """
    Delete the published builder instance and stop serving it publicly.
    """

    DomainHandler.invalidate_public_cache_on_commit([instance])

    if instance.published_to:
        instance.published_to.delete()


def connect_to_domain_pre_delete_signal():
    pre_delete.connect(before_domain_permanently_deleted, Domain)


def capture_domain_created(sender, domain, user, **kwargs):
    """
    One PostHog event per domain added to a builder. Never the domain's name.
    """

    if not settings.POSTHOG_ENABLED:
        return

    builder = domain.builder
    properties = {"builder_id": builder.id, "domain_type": domain.get_type().type}
    transaction.on_commit(
        lambda: capture_application_event(
            builder, user, "builder_domain_created", properties
        ),
        robust=True,
    )


def _types_of(queryset, registry) -> list[str]:
    """
    :return: The types of the polymorphic objects of the queryset, each once.
    """

    content_type_ids = set(queryset.values_list("content_type_id", flat=True))
    return sorted(
        {
            registry.get_by_model(
                ContentType.objects.get_for_id(content_type_id).model_class()
            ).type
            for content_type_id in content_type_ids
        }
    )


def _builder_content(builder) -> dict:
    """
    What a builder holds, as counts and types only.
    """

    on_builder = {"page__builder": builder, "page__trashed": False}
    elements = Element.objects.filter(**on_builder)
    workflow_actions = BuilderWorkflowAction.objects.filter(**on_builder)
    return {
        "page_count": Page.objects_without_shared.filter(builder=builder).count(),
        "element_count": elements.count(),
        "element_types": _types_of(elements, element_type_registry),
        "data_source_count": DataSource.objects.filter(**on_builder).count(),
        "workflow_action_count": workflow_actions.count(),
        "workflow_action_types": _types_of(
            workflow_actions, builder_workflow_action_type_registry
        ),
        "user_source_count": UserSource.objects.filter(application=builder).count(),
    }


def capture_domain_published(
    sender, domain, user, outcome, is_first_publish, duration_ms, **kwargs
):
    """
    One PostHog event per publish, about the builder being edited, never the
    published copy. A completed publish also sends what was published, as counts
    and types.
    """

    if not settings.POSTHOG_ENABLED:
        return

    builder = domain.builder
    properties = {
        "builder_id": builder.id,
        "domain_id": domain.id,
        "domain_type": domain.get_type().type,
        "outcome": str(outcome),
        "is_first_publish": is_first_publish,
        "duration_ms": round(duration_ms),
    }
    if outcome == PublishOutcome.COMPLETED:
        properties.update(_builder_content(builder))
    capture_application_event(builder, user, "builder_published", properties)


def connect_to_domain_analytics_signals():
    domain_created.connect(capture_domain_created)
    domain_published.connect(capture_domain_published)
