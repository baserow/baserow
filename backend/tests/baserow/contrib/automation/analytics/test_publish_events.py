from unittest.mock import patch

import pytest

from baserow.contrib.automation.workflows.constants import WorkflowState
from baserow.contrib.automation.workflows.exceptions import (
    AutomationWorkflowTooManyErrors,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.automation.workflows.service import AutomationWorkflowService

APPLICATION_KEYS = ["application_id", "application_type", "workspace_id"]
PUBLISH_KEYS = [
    "automation_id",
    "workflow_id",
    "trigger_type",
    "node_count",
    "node_types",
    "has_router",
    "has_iterator",
    "is_first_publish",
    "user_email",
    *APPLICATION_KEYS,
]


@pytest.mark.django_db
def test_publish_sends_what_was_published_as_counts_and_types(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user=user, name="Secret", trigger_type="periodic"
    )
    data_fixture.create_core_router_action_node(workflow=workflow)
    data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)
    data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)

    with django_capture_on_commit_callbacks(execute=True):
        AutomationWorkflowService().publish(user, workflow)
    with django_capture_on_commit_callbacks(execute=True):
        AutomationWorkflowService().publish(user, workflow)

    first, second = posthog_events.named("automation_workflow_published")
    first.assert_property_keys(PUBLISH_KEYS)
    assert first.has_person
    assert first.distinct_id == user.id
    properties = first.properties
    # The draft's ids, not the published copy's.
    assert properties["automation_id"] == workflow.automation_id
    assert properties["application_id"] == workflow.automation_id
    assert properties["application_type"] == "automation"
    assert properties["workspace_id"] == workflow.automation.workspace_id
    assert properties["workflow_id"] == workflow.id
    assert properties["trigger_type"] == "periodic"
    assert properties["node_count"] == 4
    assert properties["node_types"] == [
        "local_baserow_create_row",
        "periodic",
        "router",
    ]
    assert properties["has_router"] is True
    assert properties["has_iterator"] is False
    assert properties["is_first_publish"] is True
    assert second.properties["is_first_publish"] is False


@pytest.mark.django_db
def test_test_run_started_is_captured_as_the_member(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    action = data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)
    service = AutomationWorkflowService()

    with (
        patch.object(AutomationWorkflowHandler, "async_start_workflow"),
        django_capture_on_commit_callbacks(execute=True),
    ):
        service.toggle_test_run(user, workflow.id)
        # The second toggle cancels the test run, which isn't a new one.
        service.toggle_test_run(user, workflow.id)
        service.toggle_test_run(user, simulate_until_node_id=action.id)

    full, single_node = posthog_events.named("automation_test_run_started")
    full.assert_property_keys(
        [
            "automation_id",
            "workflow_id",
            "trigger_type",
            "simulate_until_node_type",
            "user_email",
            *APPLICATION_KEYS,
        ]
    )
    assert full.distinct_id == user.id
    assert full.properties["workflow_id"] == workflow.id
    assert full.properties["trigger_type"] == "local_baserow_rows_created"
    assert full.properties["simulate_until_node_type"] is None
    assert single_node.properties["simulate_until_node_type"] == (
        "local_baserow_create_row"
    )


@pytest.mark.django_db
def test_disabled_workflow_is_captured_without_a_person(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    published = AutomationWorkflowHandler().publish(workflow)
    published.state = WorkflowState.LIVE
    published.save()

    with (
        patch.object(
            AutomationWorkflowHandler,
            "before_run",
            side_effect=AutomationWorkflowTooManyErrors("too many"),
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        AutomationWorkflowHandler().async_start_workflow(published)

    event = posthog_events.one("automation_workflow_disabled")
    event.assert_property_keys(
        [
            "automation_id",
            "workflow_id",
            "reason",
            "$process_person_profile",
            *APPLICATION_KEYS,
        ]
    )
    assert not event.has_person
    assert event.distinct_id == f"automation_workflow_{workflow.id}"
    assert event.properties["automation_id"] == workflow.automation_id
    assert event.properties["workspace_id"] == workflow.automation.workspace_id
    assert event.properties["workflow_id"] == workflow.id
    assert event.properties["reason"] == "too_many_errors"

    # The run it refused ended too.
    run = posthog_events.one("automation_workflow_run_finished")
    assert run.properties["status"] == "disabled"


@pytest.mark.django_db
def test_publish_observes_another_publication_before_lock_acquisition(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    """Simulate another publisher winning the race for the draft lock."""
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(
        user=user, trigger_type="periodic"
    )
    service = AutomationWorkflowService()
    get_workflow = service.handler.get_workflow

    def publish_before_lock(workflow_id, **kwargs):
        if kwargs.get("for_update"):
            AutomationWorkflowHandler().publish(workflow)
        return get_workflow(workflow_id, **kwargs)

    with (
        patch.object(service.handler, "get_workflow", side_effect=publish_before_lock),
        django_capture_on_commit_callbacks(execute=True),
    ):
        service.publish(user, workflow)

    event = posthog_events.one("automation_workflow_published")
    assert event.properties["is_first_publish"] is False
