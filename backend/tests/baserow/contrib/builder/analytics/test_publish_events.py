from unittest.mock import patch

import pytest

from baserow.contrib.builder.domains.service import DomainService
from baserow.contrib.builder.domains.types import PublishOutcome, publish_outcome_for
from baserow.core.exceptions import UntrustedContentCannotBePublished
from baserow.core.integrations.exceptions import IntegrationImproperlyConfigured
from baserow.core.utils import Progress

PUBLISH_KEYS = [
    "builder_id",
    "domain_id",
    "domain_type",
    "outcome",
    "is_first_publish",
    "duration_ms",
    "application_id",
    "application_type",
    "workspace_id",
    "user_email",
]
CONTENT_KEYS = [
    "page_count",
    "element_count",
    "element_types",
    "data_source_count",
    "workflow_action_count",
    "workflow_action_types",
    "user_source_count",
]


@pytest.mark.django_db
def test_publish_sends_what_was_published_as_counts_and_types(
    data_fixture, posthog_events
):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder, name="Secret")
    data_fixture.create_builder_page(builder=builder)
    data_fixture.create_builder_heading_element(page=page)
    data_fixture.create_builder_heading_element(page=page)
    button = data_fixture.create_builder_button_element(page=page)
    data_fixture.create_notification_workflow_action(
        page=page, element=button, event="click"
    )
    data_fixture.create_builder_local_baserow_get_row_data_source(page=page)
    data_fixture.create_user_source_with_first_type(application=builder)
    domain = data_fixture.create_builder_custom_domain(
        builder=builder, domain_name="secret.example.com"
    )

    DomainService().publish(user, domain, Progress(100))
    domain.refresh_from_db()
    DomainService().publish(user, domain, Progress(100))

    first, second = posthog_events.named("builder_published")
    first.assert_property_keys([*PUBLISH_KEYS, *CONTENT_KEYS])
    assert first.has_person
    assert first.distinct_id == user.id
    properties = first.properties
    assert properties["builder_id"] == builder.id
    assert properties["application_id"] == builder.id
    assert properties["workspace_id"] == builder.workspace_id
    assert properties["domain_id"] == domain.id
    assert properties["domain_type"] == "custom"
    assert properties["outcome"] == "completed"
    assert properties["is_first_publish"] is True
    assert properties["page_count"] == 2
    assert properties["element_count"] == 3
    assert properties["element_types"] == ["button", "heading"]
    assert properties["data_source_count"] == 1
    assert properties["workflow_action_count"] == 1
    assert properties["workflow_action_types"] == ["notification"]
    assert properties["user_source_count"] == 1
    assert second.properties["is_first_publish"] is False


@pytest.mark.django_db
def test_failed_publish_sends_its_outcome(data_fixture, posthog_events):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    domain = data_fixture.create_builder_custom_domain(builder=builder)
    builder.untrusted_content = True
    builder.save()

    with pytest.raises(UntrustedContentCannotBePublished):
        DomainService().publish(user, domain, Progress(100))

    event = posthog_events.one("builder_published")
    event.assert_property_keys(PUBLISH_KEYS)
    assert event.properties["outcome"] == "untrusted_content"
    assert event.properties["is_first_publish"] is True


@pytest.mark.django_db
def test_publish_is_not_failed_by_its_event(data_fixture, posthog_events):
    user = data_fixture.create_user()
    domain = data_fixture.create_builder_custom_domain(user=user)

    with patch(
        "baserow.contrib.builder.domains.receivers.capture_application_event",
        side_effect=Exception("PostHog is down"),
    ):
        DomainService().publish(user, domain, Progress(100))

    domain.refresh_from_db()
    assert domain.published_to is not None


def test_publish_outcome_for():
    assert (
        publish_outcome_for(UntrustedContentCannotBePublished())
        == PublishOutcome.UNTRUSTED_CONTENT
    )
    assert (
        publish_outcome_for(IntegrationImproperlyConfigured("x"))
        == PublishOutcome.INTEGRATION_IMPROPERLY_CONFIGURED
    )
    assert publish_outcome_for(ValueError()) == PublishOutcome.ERROR
