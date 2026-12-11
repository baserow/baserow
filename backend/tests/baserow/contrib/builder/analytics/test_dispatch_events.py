from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.db import OperationalError
from django.http import HttpRequest
from django.urls import reverse

import pytest

from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.builder.preview import BuilderPreviewActor
from baserow.contrib.builder.workflow_actions.exceptions import (
    BuilderWorkflowActionCannotBeDispatched,
)
from baserow.contrib.builder.workflow_actions.models import EventTypes
from baserow.contrib.builder.workflow_actions.service import (
    BuilderWorkflowActionService,
)
from baserow.contrib.builder.workflow_actions.telemetry import outcome_for
from baserow.contrib.builder.workflow_actions.types import BuilderDispatchOutcome
from baserow.core.exceptions import PermissionDenied
from baserow.core.graph.types import GraphPointPosition
from baserow.core.psycopg import errors
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.types import DispatchResult
from baserow.core.user_sources.user_source_user import UserSourceUser

DISPATCH_KEYS = [
    "builder_id",
    "page_id",
    "workflow_action_type",
    "service_type",
    "event",
    "is_published",
    "outcome",
    "duration_ms",
    "application_id",
    "application_type",
    "workspace_id",
]
FORM_KEYS = ["form_field_count", "form_field_types"]

DISPATCH = (
    "baserow.contrib.builder.workflow_actions.service."
    "BuilderWorkflowActionService.dispatch_action"
)


def dispatch(user, workflow_action):
    """Dispatches as the dispatch view does."""

    service = BuilderWorkflowActionService()
    with service.observe_dispatch(user, workflow_action):
        return service.dispatch_action(
            user,
            workflow_action,
            BuilderDispatchContext(HttpRequest(), workflow_action.page),
        )


@pytest.mark.django_db
def test_editor_dispatch_is_captured_as_the_member(data_fixture, posthog_events):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    button = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button, event=EventTypes.CLICK, user=user
    )

    with patch(DISPATCH, return_value=DispatchResult(data={"secret": 1})):
        dispatch(user, workflow_action)

    event = posthog_events.one("builder_workflow_action_dispatched")
    event.assert_property_keys([*DISPATCH_KEYS, "user_email"])
    assert event.has_person
    assert event.distinct_id == user.id
    assert event.properties["builder_id"] == page.builder_id
    assert event.properties["page_id"] == page.id
    assert event.properties["workflow_action_type"] == "create_row"
    assert event.properties["service_type"] == "local_baserow_upsert_row"
    assert event.properties["event"] == "click"
    assert event.properties["is_published"] is False
    assert event.properties["outcome"] == "completed"


@pytest.mark.django_db
def test_published_dispatch_is_captured_without_a_person_under_the_draft(
    data_fixture, posthog_events
):
    editor = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=editor)
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=published)
    page = data_fixture.create_builder_page(builder=published)
    form = data_fixture.create_builder_form_container_element(page=page)
    data_fixture.create_builder_input_text_element(
        page=page, reference_element=form, position=GraphPointPosition.CHILD
    )
    data_fixture.create_builder_input_text_element(
        page=page, reference_element=form, position=GraphPointPosition.CHILD
    )
    data_fixture.create_builder_heading_element(
        page=page, reference_element=form, position=GraphPointPosition.CHILD
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=form, event=EventTypes.SUBMIT, user=editor
    )

    # Even the editor visits the published site as an anonymous visitor.
    with patch(DISPATCH, return_value=DispatchResult(data={})):
        dispatch(editor, workflow_action)
        dispatch(AnonymousUser(), workflow_action)

    events = posthog_events.named("builder_workflow_action_dispatched")
    assert len(events) == 2
    for event in events:
        event.assert_property_keys(
            [*DISPATCH_KEYS, *FORM_KEYS, "$process_person_profile"]
        )
        assert not event.has_person
        assert event.distinct_id == f"builder_{draft.id}"
        assert event.properties["builder_id"] == draft.id
        assert event.properties["application_id"] == draft.id
        assert event.properties["workspace_id"] == draft.workspace_id
        assert event.properties["page_id"] is None
        assert event.properties["is_published"] is True
        assert event.properties["event"] == "submit"
        assert event.properties["form_field_count"] == 2
        assert event.properties["form_field_types"] == ["input_text"]


@pytest.mark.django_db
def test_refused_dispatch_sends_its_outcome(data_fixture, posthog_events):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    button = data_fixture.create_builder_button_element(page=page)
    notification = data_fixture.create_notification_workflow_action(
        page=page, element=button, event=EventTypes.CLICK
    )

    with pytest.raises(BuilderWorkflowActionCannotBeDispatched):
        dispatch(user, notification)
    with pytest.raises(PermissionDenied):
        dispatch(AnonymousUser(), notification)

    not_dispatchable, denied = posthog_events.named(
        "builder_workflow_action_dispatched"
    )
    assert not_dispatchable.properties["outcome"] == "not_dispatchable"
    assert not_dispatchable.properties["service_type"] is None
    assert denied.properties["outcome"] == "denied"
    assert not denied.has_person


@pytest.mark.django_db
def test_dispatch_is_not_failed_by_its_event(data_fixture, posthog_events):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, event=EventTypes.CLICK, user=user
    )
    result = DispatchResult(data={})

    with (
        patch(DISPATCH, return_value=result),
        patch(
            "baserow.contrib.builder.workflow_actions.receivers."
            "capture_application_event",
            side_effect=Exception("PostHog is down"),
        ),
    ):
        assert dispatch(user, workflow_action) is result


@pytest.mark.parametrize(
    "exc,outcome",
    [
        (InvalidContextContentDispatchException(), "invalid_input"),
        (ServiceImproperlyConfiguredDispatchException(), "misconfigured"),
        (UnexpectedDispatchException(), "failed"),
        (BuilderWorkflowActionCannotBeDispatched(), "not_dispatchable"),
        (PermissionDenied(), "denied"),
        (ValueError(), "error"),
    ],
)
def test_outcome_for(exc, outcome):
    assert outcome_for(exc) == BuilderDispatchOutcome(outcome)


@pytest.mark.django_db
def test_preview_dispatch_is_captured_as_the_editor_who_opened_it(
    data_fixture, posthog_events
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    builder = page.builder
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, event=EventTypes.CLICK, user=user
    )
    preview_actor = BuilderPreviewActor(
        builder_id=builder.id,
        workspace_id=builder.workspace_id,
        grant_id=1,
        issued_by_user_id=user.id,
    )

    with patch(DISPATCH, return_value=DispatchResult(data={})):
        dispatch(preview_actor, workflow_action)

    event = posthog_events.one("builder_workflow_action_dispatched")
    event.assert_property_keys([*DISPATCH_KEYS, "user_email"])
    assert event.has_person
    assert event.distinct_id == user.id
    assert event.properties["is_published"] is False


@pytest.mark.django_db(transaction=True)
def test_dispatch_retried_after_a_deadlock_is_captured_once(
    api_client, data_fixture, posthog_events
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, event=EventTypes.CLICK, user=user
    )
    deadlock = OperationalError("deadlock detected")
    deadlock.__cause__ = errors.DeadlockDetected()

    with patch(DISPATCH, side_effect=[deadlock, DispatchResult(data={})]):
        response = api_client.post(
            reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id]),
            {},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == 200, response.json()
    event = posthog_events.one("builder_workflow_action_dispatched")
    assert event.properties["outcome"] == "completed"


@pytest.mark.django_db
def test_published_dispatch_by_an_app_user_has_no_person(
    api_client, data_fixture, posthog_events
):
    """
    Runs a real create-row action on a published site, as a logged-in app user,
    through the public dispatch endpoint.
    """

    owner = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=owner)
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=published)
    page = data_fixture.create_builder_page(builder=published)
    user_source, integration = data_fixture.create_user_table_and_role(
        owner, published, "Admin"
    )
    table, fields, _ = data_fixture.build_table(
        user=owner,
        database=data_fixture.create_database_application(workspace=draft.workspace),
        columns=[("Name", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Secret value'")
    button = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button, event=EventTypes.CLICK, service=service
    )
    app_user_token = str(
        UserSourceUser(
            user_source.specific, None, 1, "u", "app@example.com", role="Admin"
        )
        .get_refresh_token()
        .access_token
    )

    response = api_client.post(
        reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id]),
        {"metadata": {"data_source": {"element": button.id}}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {app_user_token}",
    )

    assert response.status_code == 200, response.json()
    assert table.get_model().objects.count() == 1
    event = posthog_events.one("builder_workflow_action_dispatched")
    event.assert_property_keys([*DISPATCH_KEYS, "$process_person_profile"])
    assert not event.has_person
    assert event.distinct_id == f"builder_{draft.id}"
    assert event.properties["outcome"] == "completed"
    assert event.properties["workspace_id"] == draft.workspace_id
    assert "app@example.com" not in str(event)
    assert "Secret value" not in str(event)


@pytest.mark.django_db
def test_data_source_dispatch_is_recorded_in_opentelemetry_only(
    data_fixture, posthog_events
):
    user = data_fixture.create_user()
    table, _, _ = data_fixture.build_table(
        user=user, columns=[("Name", "text")], rows=[["Row 1"]]
    )
    # Created on a page of a builder in the table's workspace.
    page = data_fixture.create_builder_local_baserow_list_rows_data_source(
        user=user, table=table, integration_args={"user": user}
    ).page

    with (
        patch(
            "baserow.contrib.builder.data_sources.telemetry."
            "builder_data_source_dispatch_counter"
        ) as counter,
        patch(
            "baserow.contrib.builder.data_sources.telemetry."
            "builder_data_source_dispatch_duration"
        ) as duration,
    ):
        DataSourceService().dispatch_page_data_sources(
            user,
            page,
            BuilderDispatchContext(
                HttpRequest(), page, only_expose_public_allowed_properties=False
            ),
        )

    counter.add.assert_called_once_with(
        1,
        {
            "service_type": "local_baserow_list_rows",
            "outcome": "completed",
            "is_published": False,
        },
    )
    duration.record.assert_called_once()
    assert duration.record.call_args.args[1] == {"is_published": False}
    assert posthog_events == []
