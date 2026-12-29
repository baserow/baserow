import json
import uuid
from unittest.mock import patch

from django.db import connection, transaction
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import AutomationWorkflowHistory
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.pages.models import Page
from baserow.contrib.builder.preview import (
    BuilderPreviewActor,
    BuilderPreviewGrantHandler,
    get_builder_preview_cookie_name,
)
from baserow.contrib.builder.workflow_actions.handler import (
    BuilderWorkflowActionHandler,
)
from baserow.contrib.builder.workflow_actions.models import (
    BuilderWorkflowAction,
    CoreStartWorkflowWorkflowAction,
    EventTypes,
    LogoutWorkflowAction,
    NotificationWorkflowAction,
    OpenPageWorkflowAction,
    RefreshDataSourceWorkflowAction,
)
from baserow.contrib.builder.workflow_actions.workflow_action_types import (
    CreateRowWorkflowActionType,
    DeleteRowWorkflowActionType,
    NotificationWorkflowActionType,
    RefreshDataSourceWorkflowActionType,
    UpdateRowWorkflowActionType,
)
from baserow.contrib.database.fields.field_constraints import (
    TextTypeUniqueWithEmptyConstraint,
)
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.integrations.ai.integration_types import AIIntegrationType
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowUpsertRowServiceType,
)
from baserow.core.formula.field import BASEROW_FORMULA_VERSION_INITIAL
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import (
    BASEROW_FORMULA_FORMAT_MARKDOWN,
    BASEROW_FORMULA_MODE_SIMPLE,
    BaserowFormulaObject,
)
from baserow.core.graph.types import GraphPointPosition
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.types import DispatchResult


def authenticate_builder_preview(api_client, builder, user):
    token = BuilderPreviewGrantHandler().create_grant(builder, user)
    _, session_token = BuilderPreviewGrantHandler().exchange_token(token)
    api_client.cookies[get_builder_preview_cookie_name()] = session_token


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("preview", [False, True])
@pytest.mark.parametrize("wait_for_response", [False, True])
def test_start_workflow_commits_history_before_scheduling(
    api_client, data_fixture, preview, wait_for_response
):
    """The worker must be able to read its history as soon as it is scheduled."""

    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    automation = data_fixture.create_automation_application(
        user=user, workspace=builder.workspace
    )
    workflow = data_fixture.create_automation_workflow(
        automation=automation,
        trigger_type="manual",
        trigger_service_kwargs={"wait_for_response": wait_for_response},
    )
    with transaction.atomic():
        published = AutomationWorkflowHandler().publish(workflow)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    service = data_fixture.create_core_start_workflow_service(
        workflow=workflow, integration=None
    )
    action = data_fixture.create_workflow_action(
        CoreStartWorkflowWorkflowAction,
        page=page,
        element=element,
        event=EventTypes.CLICK,
        service=service,
    )

    def worker_starts(workflow_id, history_id):
        """Read committed history as a worker would, then supply its response."""

        assert workflow_id == published.id
        # A separate connection models the worker's view of committed data.
        worker_connection = connection.copy()
        try:
            with worker_connection.cursor() as cursor:
                table = worker_connection.ops.quote_name(
                    AutomationWorkflowHistory._meta.db_table
                )
                cursor.execute(f"SELECT id FROM {table} WHERE id = %s", [history_id])
                assert cursor.fetchone() == (history_id,)
        finally:
            worker_connection.close()
        history_handler = AutomationHistoryHandler()
        history_handler.ensure_default_response(
            history_handler.get_workflow_history(history_id)
        )

    if preview:
        authenticate_builder_preview(api_client, builder, user)
        url = reverse(
            "api:builder:preview:dispatch_workflow_action",
            kwargs={"builder_id": builder.id, "workflow_action_id": action.id},
        )
        auth = {}
    else:
        url = reverse(
            "api:builder:workflow_action:dispatch",
            kwargs={"workflow_action_id": action.id},
        )
        auth = {"HTTP_AUTHORIZATION": f"JWT {token}"}

    properties = {service.id: ["status_code", "body", "headers", "body_type"]}
    with (
        patch(
            "baserow.contrib.automation.workflows.tasks.start_workflow_celery_task.delay",
            side_effect=worker_starts,
        ) as start_task,
        patch(
            "baserow.contrib.builder.handler.get_builder_used_property_names",
            return_value={"all": properties, "external": properties},
        ),
    ):
        response = api_client.post(url, {}, format="json", **auth)

    assert response.status_code == HTTP_200_OK
    start_task.assert_called_once()
    if wait_for_response:
        assert response.json() == {
            "status_code": 204,
            "body": None,
            "headers": {},
            "body_type": "empty",
        }
    else:
        assert response.data is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,event",
    [
        ("button", EventTypes.CLICK),
        ("column", EventTypes.CLICK),
        ("simple_container", EventTypes.CLICK),
        ("choice", EventTypes.CHANGE),
        ("record_selector", EventTypes.CHANGE),
        ("checkbox", EventTypes.CHANGE),
        ("rating_input", EventTypes.CHANGE),
    ],
)
def test_create_notification_workflow_action(
    api_client, data_fixture, element_type, event
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )
    workflow_action_type = NotificationWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {"type": workflow_action_type, "event": event, "element_id": element.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["type"] == workflow_action_type
    assert response_json["element_id"] == element.id
    assert response_json["event"] == event


@pytest.mark.django_db
@pytest.mark.parametrize("with_data_source", [False, True])
def test_create_refresh_data_source_workflow_action(
    api_client, data_fixture, with_data_source
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        page=page
    )
    workflow_action_type = RefreshDataSourceWorkflowActionType.type

    payload = {"type": workflow_action_type, "event": "click", "element_id": element.id}
    if with_data_source:
        payload["data_source_id"] = data_source.id

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["type"] == workflow_action_type
    assert response_json["element_id"] == element.id
    expected_data_source_id = data_source.id if with_data_source else None
    assert response_json["data_source_id"] == expected_data_source_id

    workflow_action = RefreshDataSourceWorkflowAction.objects.get(
        id=response_json["id"]
    )
    assert workflow_action.data_source_id == expected_data_source_id


@pytest.mark.django_db
def test_update_refresh_data_source_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        page=page
    )
    workflow_action = data_fixture.create_workflow_action(
        RefreshDataSourceWorkflowAction, page=page
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"data_source_id": data_source.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["data_source_id"] == data_source.id

    workflow_action.refresh_from_db()
    assert workflow_action.data_source_id == data_source.id

    response = api_client.patch(
        url,
        {"data_source_id": None},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["data_source_id"] is None

    workflow_action.refresh_from_db()
    assert workflow_action.data_source_id is None


@pytest.mark.django_db
def test_create_workflow_action_page_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow_action_type = NotificationWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": 99999})
    response = api_client.post(
        url,
        {"type": workflow_action_type, "event": "click"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_create_workflow_action_for_element_of_another_page(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    other_pages = (
        data_fixture.create_builder_page(builder=page.builder),
        page.builder.shared_page,
        data_fixture.create_builder_page(),
    )

    for other_page in other_pages:
        element = data_fixture.create_builder_button_element(page=other_page)
        response = api_client.post(
            reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id}),
            {"type": "http_request", "event": "click", "element_id": element.id},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

        assert response.status_code == HTTP_404_NOT_FOUND
        assert response.json()["error"] == "ERROR_ELEMENT_DOES_NOT_EXIST"
        assert not element.builderworkflowaction_set.exists()


@pytest.mark.django_db(transaction=True)
def test_create_workflow_action_element_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    workflow_action_type = NotificationWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {"type": workflow_action_type, "event": "click", "element_id": 9999},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("event", ["invalid", "hover", "button_click", "submit"])
@pytest.mark.parametrize("element_type", ["button", "column", "simple_container"])
def test_create_workflow_action_invalid_event(
    api_client, data_fixture, event, element_type
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )
    workflow_action_type = NotificationWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {"type": workflow_action_type, "event": event, "element_id": element.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_INVALID_WORKFLOW_ACTION_EVENT"
    assert response_json["detail"] == (
        "The event is not valid for the element the workflow action is attached to."
    )
    assert BuilderWorkflowAction.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,event",
    [
        ("choice", EventTypes.CLICK),
        ("record_selector", EventTypes.CLICK),
        ("button", EventTypes.CHANGE),
        ("input_text", EventTypes.CHANGE),
        ("checkbox", EventTypes.CLICK),
        ("rating_input", EventTypes.CLICK),
    ],
)
def test_create_workflow_action_rejects_unsupported_change_event(
    api_client, data_fixture, element_type, event
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )

    response = api_client.post(
        reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id}),
        {"type": "notification", "event": event, "element_id": element.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INVALID_WORKFLOW_ACTION_EVENT"
    assert not BuilderWorkflowAction.objects.exists()


@pytest.mark.django_db
def test_create_workflow_action_with_dynamic_event(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    table = data_fixture.create_builder_table_element(
        page=page,
        fields=[{"name": "Button", "type": "button", "config": {"label": "'go'"}}],
    )
    button_field = table.fields.get(name="Button")
    workflow_action_type = NotificationWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": workflow_action_type,
            "event": f"{button_field.uid}_click",
            "element_id": table.id,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["event"] == f"{button_field.uid}_click"

    # A uid which doesn't belong to one of the table's button fields is rejected.
    response = api_client.post(
        url,
        {
            "type": workflow_action_type,
            "event": f"{uuid.uuid4()}_click",
            "element_id": table.id,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INVALID_WORKFLOW_ACTION_EVENT"


@pytest.mark.django_db
def test_get_workflow_actions(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    workflow_action_one = data_fixture.create_notification_workflow_action(page=page)
    workflow_action_two = data_fixture.create_notification_workflow_action(page=page)

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert len(response_json) == 2
    assert response_json[0]["id"] == workflow_action_one.id
    assert response_json[1]["id"] == workflow_action_two.id


@pytest.mark.django_db
def test_delete_workflow_actions(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    workflow_action = data_fixture.create_notification_workflow_action(page=page)

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.delete(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_204_NO_CONTENT


@pytest.mark.django_db
@pytest.mark.parametrize("element_type", [None, "column", "simple_container"])
def test_patch_workflow_actions(api_client, data_fixture, element_type):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    action_kwargs = {"page": page}
    if element_type is not None:
        element = data_fixture.create_builder_element(
            type(element_type_registry.get(element_type)), page=page
        )
        action_kwargs.update(element=element, event=EventTypes.CLICK)
    workflow_action = data_fixture.create_notification_workflow_action(**action_kwargs)

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"description": "'hello'"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["description"]["formula"] == "'hello'"
    workflow_action.refresh_from_db()
    assert workflow_action.description["formula"] == "'hello'"
    if element_type is not None:
        assert response_json["event"] == "click"
        assert response_json["element_id"] == element.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,error",
    [
        (
            "get('foobar.123')",
            "The formula provider 'foobar' used "
            "in 'foobar.123' does not exist in this module.",
        ),
        ("concat('Hi', isblank('x'))", "Unsupported function 'isblank'."),
        (
            "concat('a', field_by_id(1))",
            "It is no longer possible to reference a field by it's ID in the Baserow"
            "formula language.",
        ),
    ],
)
def test_updating_workflow_actions_with_invalid_formula_arguments_throws_error(
    api_client, data_fixture, formula, error
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    workflow_action = data_fixture.create_notification_workflow_action(page=page)
    description_before = workflow_action.description

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"description": formula},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_REQUEST_BODY_VALIDATION",
        "detail": {
            "description": [{"error": error, "code": "invalid_formula_argument"}]
        },
    }
    workflow_action.refresh_from_db()
    assert workflow_action.description == description_before


class PublicTestWorkflowActionType(NotificationWorkflowActionType):
    type = "test_workflow_action"

    public_serializer_field_names = ["test"]
    public_serializer_field_overrides = {
        "test": FormulaSerializerField(
            required=False,
        ),
    }


@pytest.mark.django_db
def test_public_workflow_actions_view(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    BuilderWorkflowActionHandler().create_workflow_action(
        NotificationWorkflowActionType(), page=page
    )

    published_builder = data_fixture.create_builder_application(workspace=None)
    published_page = data_fixture.create_builder_page(builder=published_builder)
    BuilderWorkflowActionHandler().create_workflow_action(
        NotificationWorkflowActionType(), page=published_page
    )

    data_fixture.create_builder_custom_domain(
        builder=builder, published_to=published_builder
    )

    url = reverse(
        "api:builder:preview:list_workflow_actions",
        kwargs={"builder_id": builder.id, "page_id": page.id},
    )
    authenticate_builder_preview(api_client, builder, user)
    response = api_client.get(
        url,
        format="json",
    )

    response_json = response.json()
    assert len(response_json) == 1
    assert response_json[0]["type"] == NotificationWorkflowActionType.type
    del api_client.cookies[get_builder_preview_cookie_name()]

    url = reverse(
        "api:builder:domains:list_workflow_actions",
        kwargs={"page_id": published_page.id},
    )
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert len(response_json) == 1
    assert response_json[0]["type"] == NotificationWorkflowActionType.type


@pytest.mark.django_db
def test_order_workflow_actions(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, order=1
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, element=element, order=2
    )

    order = [workflow_action_two.id, workflow_action_one.id]

    url = reverse(
        "api:builder:workflow_action:order",
        kwargs={"page_id": page.id},
    )
    response = api_client.post(
        url,
        {"workflow_action_ids": order, "element_id": element.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_204_NO_CONTENT

    workflow_action_one.refresh_from_db()
    workflow_action_two.refresh_from_db()

    assert workflow_action_one.order > workflow_action_two.order


@pytest.mark.django_db
def test_order_workflow_actions_page_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    url = reverse(
        "api:builder:workflow_action:order",
        kwargs={"page_id": 99999},
    )
    response = api_client.post(
        url,
        {"workflow_action_ids": []},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_order_workflow_actions_workflow_action_does_not_exist(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)

    url = reverse(
        "api:builder:workflow_action:order",
        kwargs={"page_id": page.id},
    )
    response = api_client.post(
        url,
        {"workflow_action_ids": [9999]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_order_workflow_actions_workflow_action_not_in_element(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, order=1
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, order=2
    )

    order = [workflow_action_two.id, workflow_action_one.id]

    url = reverse(
        "api:builder:workflow_action:order",
        kwargs={"page_id": page.id},
    )
    response = api_client.post(
        url,
        {"workflow_action_ids": order, "element_id": element.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_create_create_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action_type = CreateRowWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": workflow_action_type,
            "event": "click",
            "element_id": element.id,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["type"] == workflow_action_type
    assert response_json["element_id"] == element.id

    workflow_action = CreateRowWorkflowActionType.model_class.objects.get(
        pk=response_json["id"]
    )
    assert response_json["service"] == {
        "id": workflow_action.service_id,
        "integration_id": None,
        "row_id": BaserowFormulaObject(
            formula="",
            version=BASEROW_FORMULA_VERSION_INITIAL,
            mode=BASEROW_FORMULA_MODE_SIMPLE,
        ),
        "type": LocalBaserowUpsertRowServiceType.type,
        "schema": None,
        "table_id": None,
        "field_mappings": [],
        "context_data": None,
        "context_data_schema": None,
        "sample_data": None,
    }


@pytest.mark.django_db
def test_update_create_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
        ],
        rows=[],
    )
    field = table.field_set.get(name="Animal")
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service
    service_type = service.get_type()

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {
            "service": {
                "table_id": table.id,
                "type": service_type.type,
                "integration_id": workflow_action.service.integration_id,
                "field_mappings": [
                    {"field_id": field.id, "value": "'Pony'", "enabled": True}
                ],
            }
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    service.refresh_from_db()

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["id"] == workflow_action.id
    assert response_json["element_id"] == workflow_action.element_id
    assert response_json["service"]["table_id"] == service.table_id
    assert response_json["service"]["integration_id"] == service.integration_id
    assert response_json["service"]["field_mappings"] == [
        {
            "field_id": field.id,
            "value": BaserowFormulaObject(
                formula="'Pony'",
                version=BASEROW_FORMULA_VERSION_INITIAL,
                mode=BASEROW_FORMULA_MODE_SIMPLE,
            ),
            "enabled": True,
            "trashed": False,
        }
    ]


@pytest.mark.django_db
def test_create_update_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action_type = UpdateRowWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": workflow_action_type,
            "event": "click",
            "element_id": element.id,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["type"] == workflow_action_type
    assert response_json["element_id"] == element.id

    workflow_action = UpdateRowWorkflowActionType.model_class.objects.get(
        pk=response_json["id"]
    )
    assert response_json["service"] == {
        "id": workflow_action.service_id,
        "integration_id": None,
        "type": LocalBaserowUpsertRowServiceType.type,
        "schema": None,
        "row_id": BaserowFormulaObject(
            formula="",
            version=BASEROW_FORMULA_VERSION_INITIAL,
            mode=BASEROW_FORMULA_MODE_SIMPLE,
        ),
        "table_id": None,
        "field_mappings": [],
        "context_data": None,
        "context_data_schema": None,
        "sample_data": None,
    }


@pytest.mark.django_db
def test_update_update_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
        ],
        rows=[
            ["Badger"],
        ],
    )
    model = table.get_model()
    first_row = model.objects.get()
    field = table.field_set.get(name="Animal")
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service
    service_type = service.get_type()

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {
            "service": {
                "id": workflow_action.service_id,
                "table_id": table.id,
                "row_id": first_row.id,
                "type": service_type.type,
                "integration_id": workflow_action.service.integration_id,
                "field_mappings": [
                    {"field_id": field.id, "value": "'Pony'", "enabled": True}
                ],
            },
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    service.refresh_from_db()

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["id"] == workflow_action.id
    assert response_json["element_id"] == workflow_action.element_id

    assert response_json["service"]["table_id"] == table.id
    assert response_json["service"]["row_id"]["formula"] == str(first_row.id)
    assert (
        response_json["service"]["integration_id"]
        == workflow_action.service.integration_id
    )
    assert response_json["service"]["field_mappings"] == [
        {
            "field_id": field.id,
            "value": BaserowFormulaObject(
                formula="'Pony'",
                version=BASEROW_FORMULA_VERSION_INITIAL,
                mode=BASEROW_FORMULA_MODE_SIMPLE,
            ),
            "enabled": True,
            "trashed": False,
        }
    ]


@pytest.mark.django_db
def test_update_workflow_action_service_without_type(api_client, data_fixture):
    """
    The service type is pinned by the action type, so a payload that leaves it
    out must still validate instead of failing on the polymorphic serializer.
    """

    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Animal", "text")],
        rows=[["Badger"]],
    )
    first_row = table.get_model().objects.get()
    field = table.field_set.get(name="Animal")
    page = data_fixture.create_builder_page(
        user=user,
        builder=data_fixture.create_builder_application(
            workspace=table.database.workspace
        ),
    )
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {
            "service": {
                "table_id": table.id,
                "row_id": str(first_row.id),
                "integration_id": workflow_action.service.integration_id,
                "field_mappings": [
                    {"field_id": field.id, "value": "'Pony'", "enabled": True}
                ],
            },
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["service"]["type"] == LocalBaserowUpsertRowServiceType.type
    assert response_json["service"]["table_id"] == table.id
    assert response_json["service"]["row_id"]["formula"] == str(first_row.id)


@pytest.mark.django_db
def test_update_workflow_action_service_with_invalid_type(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"service": {"type": "local_baserow_upsert_row1"}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"]["service"]["type"][0]["code"] == "type_mismatch"


@pytest.mark.django_db
@pytest.mark.parametrize("service_type", [["local_baserow_upsert_row"], {"a": 1}, 1])
def test_update_workflow_action_service_with_a_non_string_type(
    api_client, data_fixture, service_type
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"service": {"type": service_type}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"]["service"]["type"][0]["code"] == "invalid_type"


@pytest.mark.django_db
def test_update_workflow_action_service_with_a_type_the_action_does_not_use(
    api_client, data_fixture
):
    """
    The action type pins the service type, so naming another registered type
    would only pick which serializer the values are checked against and then
    silently drop them. It must be refused instead.
    """

    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"service": {"type": "local_baserow_get_row", "row_id": "'42'"}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    type_error = response_json["detail"]["service"]["type"][0]
    assert type_error["code"] == "type_mismatch"
    assert "local_baserow_get_row" in type_error["error"]
    assert LocalBaserowUpsertRowServiceType.type in type_error["error"]


@pytest.mark.django_db
def test_dispatch_local_baserow_create_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
            ("Color", "text"),
        ],
        rows=[],
    )
    color_field = table.field_set.get(name="Color")
    animal_field = table.field_set.get(name="Animal")
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.field_mappings.create(field=color_field, value="'Brown'")
    service.field_mappings.create(field=animal_field, value="'Horse'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {workflow_action.service.id: ["id", color_field.db_column]},
            "external": {workflow_action.service.id: ["id", color_field.db_column]},
        }
        response = api_client.post(
            url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()

    assert "id" in response_json
    assert response_json[color_field.name] == "Brown"
    assert animal_field.name not in response_json

    service.refresh_from_db()

    assert service.sample_data["data"][color_field.name] == "Brown"
    assert animal_field.name not in service.sample_data["data"]
    assert service.sample_data["status"] == HTTP_200_OK


@pytest.mark.django_db
def test_create_row_action_uses_clicked_property_row_of_get_row_source(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    products = data_fixture.create_database_table(user=user)
    product_name = data_fixture.create_text_field(
        table=products, name="Name", primary=True
    )
    suppliers = data_fixture.create_database_table(
        database=products.database, user=user
    )
    linked_products = data_fixture.create_link_row_field(
        table=suppliers, link_row_table=products, name="Products"
    )
    first_product = RowHandler().create_row(
        user, products, values={product_name.db_column: "Oil"}
    )
    second_product = RowHandler().create_row(
        user, products, values={product_name.db_column: "Pork"}
    )
    supplier = RowHandler().create_row(
        user,
        suppliers,
        values={linked_products.db_column: [first_product.id, second_product.id]},
    )

    builder = data_fixture.create_builder_application(
        user=user, workspace=products.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        user=user,
        page=page,
        table=suppliers,
        row_id=str(supplier.id),
        integration_args={"authorized_user": user},
    )
    property_table = data_fixture.create_builder_table_element(
        page=page,
        data_source=data_source,
        schema_property=linked_products.db_column,
        fields=[{"name": "Create", "type": "button", "config": {"label": "'Create'"}}],
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=property_table, event=EventTypes.CLICK, user=user
    )
    action_service = workflow_action.service.specific
    action_service.table = products
    action_service.save()
    action_service.field_mappings.create(
        field=product_name,
        value="concat('New: ', get('current_record.value'))",
    )

    response = api_client.post(
        reverse(
            "api:builder:workflow_action:dispatch",
            kwargs={"workflow_action_id": workflow_action.id},
        ),
        {"metadata": json.dumps({"current_record": {"index_path": [1]}})},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert list(
        products.get_model()
        .objects.filter(id__gt=second_product.id)
        .values_list(product_name.db_column, flat=True)
    ) == ["New: Pork"]


@pytest.mark.django_db
def test_dispatch_workflow_action_in_preview_without_user_source_authentication(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table, fields, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Preview row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        service=service,
    )

    original_dispatch = BuilderWorkflowActionHandler.dispatch_workflow_action

    def dispatch_without_user_source(handler, workflow_action, dispatch_context):
        assert isinstance(dispatch_context.request.user, BuilderPreviewActor)
        assert dispatch_context.request.user_source_user.is_anonymous
        return original_dispatch(handler, workflow_action, dispatch_context)

    authenticate_builder_preview(api_client, builder, user)
    with (
        patch(
            "baserow.contrib.builder.handler.get_builder_used_property_names",
            return_value={
                "all": {service.id: ["id", fields[0].db_column]},
                "external": {service.id: ["id", fields[0].db_column]},
            },
        ),
        patch.object(
            BuilderWorkflowActionHandler,
            "dispatch_workflow_action",
            side_effect=dispatch_without_user_source,
            autospec=True,
        ),
    ):
        response = api_client.post(
            reverse(
                "api:builder:preview:dispatch_workflow_action",
                kwargs={
                    "builder_id": builder.id,
                    "workflow_action_id": workflow_action.id,
                },
            ),
            {},
            format="json",
        )

    assert response.status_code == HTTP_200_OK
    assert list(
        table.get_model().objects.values_list(fields[0].db_column, flat=True)
    ) == ["Preview row"]
    service.refresh_from_db()
    assert service.sample_data["data"][fields[0].name] == "Preview row"
    assert service.sample_data["status"] == HTTP_200_OK


@pytest.mark.django_db
def test_dispatch_workflow_action_in_preview_with_user_source_authentication(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    table, fields, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Preview row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        service=service,
    )
    user_source = data_fixture.create_local_baserow_table_user_source(
        application=builder,
        integration=integration,
        user=user,
    )
    user_source_row = user_source.table.get_model().objects.first()
    user_source_user = data_fixture.create_user_source_user(
        user_source=user_source, user_id=user_source_row.id
    )

    def dispatch_with_user_source(workflow_action, dispatch_context):
        assert dispatch_context.request.user_source_user.id == user_source_row.id
        return DispatchResult()

    authenticate_builder_preview(api_client, builder, user)
    with patch.object(
        BuilderWorkflowActionHandler,
        "dispatch_workflow_action",
        side_effect=dispatch_with_user_source,
    ):
        response = api_client.post(
            reverse(
                "api:builder:preview:dispatch_workflow_action",
                kwargs={
                    "builder_id": builder.id,
                    "workflow_action_id": workflow_action.id,
                },
            ),
            {},
            format="json",
            HTTP_AUTHORIZATION=(
                f"JWT {user_source_user.get_refresh_token().access_token}"
            ),
        )

    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_dispatch_local_baserow_delete_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[("Animal", "text")],
        rows=[["Horse"]],
    )
    model = table.get_model()
    first_row = model.objects.all()[0]
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    delete_service = data_fixture.create_local_baserow_delete_row_service(
        integration=integration,
        table=table,
        row_id=f"'{first_row.id}'",
    )
    workflow_action = data_fixture.create_local_baserow_delete_row_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        service=delete_service,
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    response = api_client.post(
        url,
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    # A deletion returns 204 with no body: the response must be empty, not a
    # serialized `{}` dict.
    assert response.status_code == HTTP_204_NO_CONTENT
    assert response.data is None
    assert response.content == b""
    # The row was actually deleted.
    assert model.objects.filter(id=first_row.id).exists() is False


@pytest.mark.django_db
def test_dispatch_published_workflow_action_does_not_update_sample_data(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
            ("Color", "text"),
        ],
        rows=[],
    )
    color_field = table.field_set.get(name="Color")
    animal_field = table.field_set.get(name="Animal")
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    published_builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=builder, published_to=published_builder
    )
    page = data_fixture.create_builder_page(user=user, builder=published_builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.field_mappings.create(field=color_field, value="'Brown'")
    service.field_mappings.create(field=animal_field, value="'Horse'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {workflow_action.service.id: ["id", color_field.db_column]},
            "external": {workflow_action.service.id: ["id", color_field.db_column]},
        }
        response = api_client.post(
            url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    service.refresh_from_db()
    assert service.sample_data is None


@pytest.mark.django_db
def test_dispatch_local_baserow_create_row_workflow_action_field_constraint(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)

    # Create a field that has a constraint, e.g. unique
    fruit_field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="text",
        name="Unique fruit",
        field_constraints=[
            {"type_name": TextTypeUniqueWithEmptyConstraint.constraint_name}
        ],
    )

    model = table.get_model()
    model.objects.create(**{f"field_{fruit_field.id}": "Apple"})

    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.field_mappings.create(field=fruit_field, value="'Apple'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.post(
        url,
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT"
    assert (
        response_json["detail"]
        == f"Cannot create rows in table {table.id} because it violates a field constraint."
    )


@pytest.mark.django_db
def test_dispatch_local_baserow_update_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
            ("Color", "text"),
        ],
        rows=[["Horse", "Brown"]],
    )
    model = table.get_model()
    first_row = model.objects.all()[0]
    color_field = table.field_set.get(name="Color")
    animal_field = table.field_set.get(name="Animal")
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        user=user,
    )
    service = workflow_action.service.specific
    service.table = table
    service.row_id = f"'{first_row.id}'"
    service.field_mappings.create(field=color_field, value="'Blue'")
    service.field_mappings.create(field=animal_field, value="'Horse'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {workflow_action.service.id: ["id", color_field.db_column]},
            "external": {workflow_action.service.id: ["id", color_field.db_column]},
        }
        response = api_client.post(
            url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["id"] == first_row.id

    assert response_json[color_field.name] == "Blue"
    assert animal_field.name not in response_json


@pytest.mark.django_db
@pytest.mark.parametrize(
    "row_id,error,detail",
    [
        (
            "",
            "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
            "A row ID is required to update a row.",
        ),
        (
            "  ",
            "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
            "A row ID is required to update a row.",
        ),
        (
            "'0'",
            "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
            "The row with id 0 does not exist.",
        ),
        (
            "''",
            "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT",
            'Value error for "row_id": The value is required',
        ),
    ],
)
def test_dispatch_local_baserow_update_row_workflow_action_without_a_row_to_update(
    api_client, data_fixture, row_id, error, detail
):
    user, token = data_fixture.create_user_and_token()
    table, fields, rows = data_fixture.build_table(
        user=user, columns=[("Animal", "text")], rows=[["Horse"]]
    )
    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.row_id = row_id
    service.field_mappings.create(field=fields[0], value="'Cow'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.post(
        url, {}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": error,
        "detail": detail,
    }
    assert [r.id for r in table.get_model().objects.all()] == [rows[0].id]


@pytest.mark.django_db
def test_dispatch_local_baserow_update_row_workflow_action_field_constraint(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)

    # Create a field that has a constraint, e.g. unique
    fruit_field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="text",
        name="Unique fruit",
        field_constraints=[
            {"type_name": TextTypeUniqueWithEmptyConstraint.constraint_name}
        ],
    )

    model = table.get_model()
    model.objects.create(**{f"field_{fruit_field.id}": "Apple"})
    # Create another row, which we'll update to 'Apple' to simulate a unique constraint
    second_row = model.objects.create(**{f"field_{fruit_field.id}": "Banana"})

    builder = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.row_id = f"'{second_row.id}'"
    service.field_mappings.create(field=fruit_field, value="'Apple'")
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.post(
        url,
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT"
    assert (
        response_json["detail"]
        == f"The row with id {second_row.id} violates a field constraint."
    )


@pytest.mark.django_db
def test_dispatch_local_baserow_upsert_row_workflow_action_with_current_record(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    builder = data_fixture.create_builder_application(workspace=workspace)
    table = TableHandler().create_table_and_fields(
        user=user,
        database=database,
        name=data_fixture.fake.name(),
        fields=[
            ("Index", "text", {}),
        ],
    )
    index = table.field_set.get(name="Index")
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user, authorized_user=user
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        table=table,
        integration=integration,
    )
    service.field_mappings.create(
        field=index, value='concat("Index ", get("current_record.__idx__"))'
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, service=service, element=element, event=EventTypes.CLICK
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {workflow_action.service.id: [index.db_column]},
            "external": {workflow_action.service.id: [index.db_column]},
        }
        payload = {
            "metadata": json.dumps(
                {"current_record": {"index_path": [123], "record_id": 123}}
            )
        }
        response = api_client.post(
            url,
            payload,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert "id" not in response_json
    assert response_json[index.name] == "Index 123"


@pytest.mark.django_db(transaction=True)
def test_dispatch_local_baserow_upsert_row_workflow_action_with_unmatching_index_and_record_id(
    api_client, data_fixture
):
    with transaction.atomic():
        user, token = data_fixture.create_user_and_token()
        workspace = data_fixture.create_workspace(user=user)
        database = data_fixture.create_database_application(workspace=workspace)
        table = TableHandler().create_table_and_fields(
            user=user,
            database=database,
            name=data_fixture.fake.name(),
            fields=[
                ("Category", "text", {}),
            ],
        )
        field = table.field_set.get()
        rows = (
            RowHandler()
            .create_rows(
                user,
                table,
                rows_values=[
                    {f"field_{field.id}": "Community Engagement"},
                    {f"field_{field.id}": "Construction"},
                    {f"field_{field.id}": "Complex Construction Design"},
                    {f"field_{field.id}": "Simple Construction Design"},
                    {f"field_{field.id}": "Landscape Design"},
                    {f"field_{field.id}": "Infrastructure Design"},
                ],
            )
            .created_rows
        )

    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user, authorized_user=user
    )
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        user=user,
        page=page,
        integration=integration,
        table=table,
    )
    table_element = data_fixture.create_builder_table_element(
        page=page,
        data_source=data_source,
        fields=[
            {
                "name": "Button",
                "type": "button",
                "config": {"value": f"'Click me'"},
            },
        ],
    )
    table_element.property_options.create(
        schema_property=field.db_column,
        sortable=True,
        filterable=True,
        searchable=True,
    )

    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page,
        element=table_element,
        event=EventTypes.CLICK,
        user=user,
    )
    service = workflow_action.service.specific
    service.table = table
    service.row_id = "get('current_record.id')"
    service.save()
    service.field_mappings.create(
        field=field, value=f"concat('Updated row ', get('current_record.id'))"
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {workflow_action.service.id: ["id", field.db_column]},
            "external": {workflow_action.service.id: ["id", field.db_column]},
        }
        model = table.get_model()

        payload = {
            "metadata": json.dumps(
                {
                    "current_record": {"index_path": [0], "record_id": rows[2].id},
                    "data_source": {"element": table_element.id},
                }
            )
        }

        # Dispatch at index=0 but row 3 id, this will be "Complex Construction Design".
        response = api_client.post(
            url,
            payload,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

        assert response.status_code == HTTP_200_OK
        row3 = model.objects.get(pk=rows[2].id)
        assert getattr(row3, field.db_column) == f"Updated row {rows[2].id}"

        payload = {
            "metadata": json.dumps(
                {
                    "current_record": {"index_path": [0], "record_id": rows[3].id},
                    "data_source": {"element": table_element.id},
                }
            )
        }

        # Dispatch at index=0 but row 4 id,
        # this will now be "Simple Construction Design".
        response = api_client.post(
            url,
            payload,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        row4 = model.objects.get(pk=rows[3].id)
        assert getattr(row4, field.db_column) == f"Updated row {rows[3].id}"


@pytest.mark.django_db
def test_dispatch_local_baserow_update_row_workflow_action_using_formula_with_data_source(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    wa_table, wa_fields, wa_rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Animal", "text"),
            ("Color", "text"),
        ],
        rows=[["Horse", "Brown"]],
    )
    first_row = wa_rows[0]
    color_field = wa_table.field_set.get(name="Color")
    animal_field = wa_table.field_set.get(name="Animal")

    builder = data_fixture.create_builder_application(
        user=user, workspace=wa_table.database.workspace
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)

    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        user=user,
    )

    table, fields, rows = data_fixture.build_table(
        database=wa_table.database,
        user=user,
        columns=[
            ("Name", "text"),
            ("My Color", "text"),
        ],
        rows=[
            ["BMW", "Blue"],
            ["Audi", "Orange"],
            ["Volkswagen", "White"],
            ["Volkswagen", "Green"],
        ],
    )
    table2, fields2, rows2 = data_fixture.build_table(
        database=wa_table.database,
        user=user,
        columns=[
            ("Id", "text"),
        ],
        rows=[
            ["42"],
            [f"{rows[1].id}"],
            ["44"],
            ["45"],
        ],
    )
    integration = data_fixture.create_local_baserow_integration(
        user=user, application=builder
    )
    shared_page = builder.shared_page

    shared_data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        user=user,
        page=shared_page,
        integration=integration,
        table=table2,
        row_id=f"'{rows2[1].id}'",
        name="Id source",
    )

    # This data source use the shared data source
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        user=user,
        page=page,
        integration=integration,
        table=table,
        row_id=f"get('data_source.{shared_data_source.id}.{fields2[0].db_column}')",
        name="Item",
    )

    service = workflow_action.service.specific
    service.table = wa_table
    service.row_id = f"'{first_row.id}'"
    # from the local data source
    service.field_mappings.create(
        field=color_field,
        value=f"get('data_source.{data_source.id}.{fields[1].db_column}')",
    )
    # From the shared data source
    service.field_mappings.create(
        field=animal_field,
        value=f"get('data_source.{shared_data_source.id}.{fields2[0].db_column}')",
    )
    service.save()

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )

    with patch(
        "baserow.contrib.builder.handler.get_builder_used_property_names"
    ) as used_properties_mock:
        used_properties_mock.return_value = {
            "all": {
                data_source.service.id: [fields[1].db_column],
                shared_data_source.service.id: [fields2[0].db_column],
                workflow_action.service.id: [
                    color_field.db_column,
                    animal_field.db_column,
                ],
            },
            "external": {
                data_source.service.id: [fields[1].db_column],
                shared_data_source.service.id: [fields2[0].db_column],
                workflow_action.service.id: [
                    color_field.db_column,
                    animal_field.db_column,
                ],
            },
        }
        response = api_client.post(
            url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json[color_field.name] == "Orange"
    assert response_json[animal_field.name] == f"{rows[1].id}"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "raw_body,type_name",
    [("null", "NoneType"), ("[]", "list"), ('"x"', "str"), ("1", "int")],
)
def test_dispatch_workflow_action_with_non_object_body(
    api_client, data_fixture, raw_body, type_name
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(user=user, builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.post(
        url,
        raw_body,
        content_type="application/json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_REQUEST_BODY_VALIDATION",
        "detail": {
            "non_field_errors": [
                {
                    "code": "invalid",
                    "error": "Invalid data. Expected types are: dict, but got "
                    f"{type_name}.",
                }
            ]
        },
    }


@pytest.mark.django_db
def test_dispatch_workflow_action_with_invalid_form_data(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    database = data_fixture.create_database_application(workspace=builder.workspace)
    table = data_fixture.create_database_table(database=database)
    field = data_fixture.create_text_field(table=table)
    page = data_fixture.create_builder_page(user=user, builder=builder)
    button_element = data_fixture.create_builder_button_element(page=page)
    input_text_element = data_fixture.create_builder_input_text_element(
        page=page, required=True
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button_element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.save()
    service.field_mappings.create(
        field=field, value=f"get('form_data.{input_text_element.id}')"
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    payload = {"metadata": json.dumps({"form_data": {input_text_element.id: ""}})}
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT",
        "detail": f'Value error for field "{field.name}": The value is required',
    }


@pytest.mark.django_db
def test_create_delete_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action_type = DeleteRowWorkflowActionType.type

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": workflow_action_type,
            "event": "click",
            "element_id": element.id,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["type"] == workflow_action_type
    assert response_json["element_id"] == element.id

    workflow_action = DeleteRowWorkflowActionType.model_class.objects.get(
        pk=response_json["id"]
    )
    assert response_json["service"] == {
        "id": workflow_action.service_id,
        "integration_id": None,
        "row_id": BaserowFormulaObject(
            formula="",
            version=BASEROW_FORMULA_VERSION_INITIAL,
            mode=BASEROW_FORMULA_MODE_SIMPLE,
        ),
        "type": DeleteRowWorkflowActionType.service_type,
        "schema": None,
        "table_id": None,
        "context_data": None,
        "context_data_schema": None,
        "sample_data": None,
    }


@pytest.mark.django_db
def test_update_delete_row_workflow_action(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_delete_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK
    )
    service = workflow_action.service
    service_type = service.get_type()

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {
            "service": {
                "row_id": "123",
                "table_id": table.id,
                "type": service_type.type,
                "integration_id": workflow_action.service.integration_id,
            },
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    service.refresh_from_db()

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["id"] == workflow_action.id
    assert response_json["element_id"] == workflow_action.element_id
    assert response_json["service"]["row_id"] == service.row_id
    assert response_json["service"]["table_id"] == service.table_id
    assert response_json["service"]["integration_id"] == service.integration_id


@pytest.fixture
def workflow_action_hidden_fields_fixture(data_fixture):
    """Fixture to help test hidden fields related to Workflow Actions."""

    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    table, fields, _ = data_fixture.build_table(
        user=user,
        database=data_fixture.create_database_application(workspace=workspace),
        columns=[
            ("Food", "text"),
            ("Spiciness", "number"),
            ("Color", "text"),
        ],
        rows=[
            ["Paneer Tikka", 5, "Red"],
            ["Gobi Manchurian", 8, "Yellow"],
        ],
    )
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        user=user, application=builder
    )
    page = data_fixture.create_builder_page(builder=builder)

    # Create the button and workflow actions
    button = data_fixture.create_builder_button_element(page=page)

    service = data_fixture.create_local_baserow_upsert_row_service(
        table=table,
        integration=integration,
    )
    service.field_mappings.create(
        field=fields[0],
        value=f"'Palak Paneer'",
    )
    service.field_mappings.create(
        field=fields[1],
        value=f"'3'",
    )
    service.field_mappings.create(
        field=fields[2],
        value=f"'Green'",
    )

    return {
        "user": user,
        "token": token,
        "page": page,
        "service": service,
        "integration": integration,
        "button": button,
        "fields": fields,
    }


@pytest.mark.django_db
def test_workflow_action_dispatch_does_not_return_fields(
    data_fixture, api_client, workflow_action_hidden_fields_fixture
):
    """
    An Integration test to ensure that a Workflow Action does not return any
    field information by default.
    """

    page = workflow_action_hidden_fields_fixture["page"]
    service = workflow_action_hidden_fields_fixture["service"]
    button = workflow_action_hidden_fields_fixture["button"]
    token = workflow_action_hidden_fields_fixture["token"]

    action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        service=service,
        element=button,
        event=EventTypes.CLICK,
    )

    url = reverse(
        "api:builder:workflow_action:dispatch", kwargs={"workflow_action_id": action.id}
    )
    response = api_client.post(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200

    # Ensure that field information is not returned.
    assert response.json() == {}


@pytest.mark.django_db
def test_notification_action_can_access_the_field_of_previous_action(
    data_fixture, api_client, workflow_action_hidden_fields_fixture
):
    """
    An Integration test to ensure that a chained Workflow Action has access to
    the Previous Action field. In this test, there are two Workflow Actions:
    'Create Row' followed by a 'Show Notification'.

    When dispatching a Workflow Action, the response will not contain any field
    information by default.

    However, if a field is explicitly referenced, e.g. in a Show Notification
    Workflow Action where the description uses the field, that field will
    be returned in the dispatch response. The field is needed for the frontend
    to correctly display the value.
    """

    page = workflow_action_hidden_fields_fixture["page"]
    service = workflow_action_hidden_fields_fixture["service"]
    button = workflow_action_hidden_fields_fixture["button"]
    fields = workflow_action_hidden_fields_fixture["fields"]
    token = workflow_action_hidden_fields_fixture["token"]

    action_1 = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        service=service,
        element=button,
        event=EventTypes.CLICK,
    )

    # This second workflow action references the field that was just created
    # by the first workflow action.
    _ = data_fixture.create_notification_workflow_action(
        page=page,
        element=button,
        event=EventTypes.CLICK,
        description=f"get('previous_action.{action_1.id}.{fields[0].db_column}')",
        title=f"'hello world'",
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": action_1.id},
    )
    response = api_client.post(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200

    # Since the first field was used in action_2, the dispatch response action
    # returns the field so that the frontend can display the value.
    #
    # Conversely, the other DB columns aren't returned, since they aren't used.
    assert response.json() == {
        fields[0].name: "Palak Paneer",
    }


@pytest.mark.django_db
def test_create_row_action_can_access_the_field_of_previous_action(
    data_fixture, api_client, workflow_action_hidden_fields_fixture
):
    """
    An Integration test to ensure that a chained Workflow Action has access to
    the Previous Action field. In this test, there are two Workflow Actions:
    'Create Row' followed by another 'Create row'.

    The second 'Create row' creates a new row in a different table, inserting
    the `id` of the previous 'Create row' action.
    """

    user = workflow_action_hidden_fields_fixture["user"]
    page = workflow_action_hidden_fields_fixture["page"]
    service = workflow_action_hidden_fields_fixture["service"]
    button = workflow_action_hidden_fields_fixture["button"]
    token = workflow_action_hidden_fields_fixture["token"]
    integration = workflow_action_hidden_fields_fixture["integration"]

    action_1 = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        service=service,
        element=button,
        event=EventTypes.CLICK,
    )

    table_2, fields_2, _ = data_fixture.build_table(
        database=service.table.database,
        user=user,
        columns=[
            ("Name", "text"),
        ],
        rows=[],
    )
    service_2 = data_fixture.create_local_baserow_upsert_row_service(
        table=table_2,
        integration=integration,
    )
    service_2.field_mappings.create(
        field=fields_2[0],
        value=f"get('previous_action.{action_1.id}.id')",
    )
    # This second workflow action references the field that was just created
    # by the first workflow action.
    action_2 = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page,
        element=button,
        service=service_2,
        event=EventTypes.CLICK,
    )

    mock_dispatch_id = "3ae8b86c-6f5d-4215-918a-dd1aad85eb3a"
    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": action_1.id},
    )
    payload = {
        "metadata": json.dumps(
            {
                "previous_action": {
                    "current_dispatch_id": mock_dispatch_id,
                }
            }
        )
    }
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {}

    # Ensure that the 2nd table currently has zero rows
    assert action_2.service.table.get_model().objects.all().count() == 0

    # Now dispatch the 2nd Workflow Action
    payload = {
        "metadata": json.dumps(
            {
                "previous_action": {
                    "current_dispatch_id": mock_dispatch_id,
                    action_1.id: {},
                },
            }
        )
    }
    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": action_2.id},
    )
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {}

    results = table_2.get_model().objects.all()
    assert len(results) == 1
    # The ID of the new row that was created by the first Workflow Action
    row_id = action_1.service.table.get_model().objects.all()[2].id
    assert getattr(results[0], fields_2[0].db_column) == str(row_id)


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ["user_source", "anonymous", "other_builder"])
@pytest.mark.parametrize("endpoint", ["data_source", "workflow"])
def test_public_dispatch_authentication(api_client, data_fixture, actor, endpoint):
    """Public dispatch accepts its own external users and rejects other Builders."""
    user = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=user)
    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=draft.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    if endpoint == "workflow":
        element = data_fixture.create_builder_button_element(page=page)
        service = data_fixture.create_local_baserow_upsert_row_service(
            integration=integration, table=table
        )
        service.field_mappings.create(field=fields[0], value="'Public row'")
        workflow = data_fixture.create_local_baserow_create_row_workflow_action(
            page=page, element=element, event=EventTypes.CLICK, service=service
        )
        url = reverse("api:builder:workflow_action:dispatch", args=[workflow.id])
    else:
        data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
            page=page, integration=integration, table=table, user=user
        )
        url = reverse("api:builder:domains:public_dispatch", args=[data_source.id])

    headers = {}
    if actor != "anonymous":
        source_builder = builder
        if actor == "other_builder":
            source_builder = data_fixture.create_builder_application(workspace=None)
            data_fixture.create_builder_custom_domain(
                builder=data_fixture.create_builder_application(user=user),
                published_to=source_builder,
            )
        source = data_fixture.create_local_baserow_table_user_source(
            application=source_builder,
            integration=data_fixture.create_local_baserow_integration(
                application=source_builder, user=user
            ),
            user=user,
        )
        row = source.table.get_model().objects.first()
        external_user = data_fixture.create_user_source_user(
            user_source=source, user_id=row.id
        )
        headers["HTTP_AUTHORIZATION"] = (
            f"JWT {external_user.get_refresh_token().access_token}"
        )

    response = api_client.post(url, {}, format="json", **headers)
    assert response.status_code == (401 if actor == "other_builder" else 200), (
        response.json()
    )
    if actor == "other_builder":
        assert response.json()["error"] == "PERMISSION_DENIED"
    if endpoint == "workflow":
        assert table.get_model().objects.count() == (
            0 if actor == "other_builder" else 1
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "actor,page_visibility,element_kwargs,event,expected_status",
    [
        ("anonymous", "all", {"visibility": "all"}, EventTypes.CLICK, 200),
        ("anonymous", "all", {"visibility": "logged-in"}, EventTypes.CLICK, 401),
        ("anonymous", "logged-in", {"visibility": "all"}, EventTypes.CLICK, 401),
        ("anonymous", "all", None, EventTypes.CLICK, 200),
        ("anonymous", "logged-in", None, EventTypes.CLICK, 401),
        ("user_source", "logged-in", None, EventTypes.CLICK, 200),
        ("user_source", "all", {"visibility": "not-logged"}, EventTypes.CLICK, 401),
        (
            "user_source",
            "all",
            {"role_type": "disallow_all_except", "roles": ["admin"]},
            EventTypes.CLICK,
            401,
        ),
        (
            "user_source",
            "all",
            {"role_type": "disallow_all_except", "roles": ["member"]},
            EventTypes.CLICK,
            200,
        ),
        (
            "user_source",
            "all",
            {"role_type": "allow_all_except", "roles": ["member"]},
            EventTypes.CLICK,
            401,
        ),
        # An after-login action is dispatched by the user who has just logged
        # in, but its login form was submitted by a logged-out visitor, so the
        # element only has to be visible to that visitor or to the new user.
        (
            "user_source",
            "all",
            {"visibility": "not-logged"},
            EventTypes.AFTER_LOGIN,
            200,
        ),
        (
            "user_source",
            "all",
            {"role_type": "disallow_all_except", "roles": ["admin"]},
            EventTypes.AFTER_LOGIN,
            200,
        ),
        (
            "user_source",
            "all",
            {"visibility": "logged-in"},
            EventTypes.AFTER_LOGIN,
            200,
        ),
        ("anonymous", "all", {"visibility": "logged-in"}, EventTypes.AFTER_LOGIN, 401),
        # A Baserow account has no role on a published builder, whether it edits
        # the builder it was published from or not, so it gets what a logged-out
        # visitor gets.
        ("baserow_user", "all", {"visibility": "all"}, EventTypes.CLICK, 200),
        ("baserow_user", "all", {"visibility": "not-logged"}, EventTypes.CLICK, 200),
        ("baserow_user", "all", None, EventTypes.CLICK, 200),
        ("baserow_user", "all", {"visibility": "logged-in"}, EventTypes.CLICK, 401),
        ("baserow_user", "logged-in", {"visibility": "all"}, EventTypes.CLICK, 401),
        ("baserow_user", "logged-in", None, EventTypes.CLICK, 401),
        (
            "baserow_user",
            "all",
            {
                "visibility": "logged-in",
                "role_type": "disallow_all_except",
                "roles": ["admin"],
            },
            EventTypes.CLICK,
            401,
        ),
        (
            "baserow_user",
            "all",
            {"visibility": "logged-in"},
            EventTypes.AFTER_LOGIN,
            401,
        ),
        ("editor", "all", {"visibility": "all"}, EventTypes.CLICK, 200),
        ("editor", "all", {"visibility": "logged-in"}, EventTypes.CLICK, 401),
        ("editor", "logged-in", None, EventTypes.CLICK, 401),
        # A published builder doesn't authenticate its own users next to a
        # Baserow account, so an app user sent on the secondary header doesn't
        # make the Baserow account more than a logged-out visitor.
        (
            "baserow_user_and_user_source",
            "all",
            {"visibility": "logged-in"},
            EventTypes.CLICK,
            401,
        ),
        ("baserow_user_and_user_source", "logged-in", None, EventTypes.CLICK, 401),
        # A user of another builder sent on the secondary header doesn't make a
        # visitor logged in.
        (
            "other_builder_user_source",
            "all",
            {"visibility": "logged-in"},
            EventTypes.CLICK,
            401,
        ),
        ("other_builder_user_source", "logged-in", None, EventTypes.CLICK, 401),
    ],
)
def test_public_dispatch_respects_element_and_page_visibility(
    api_client,
    data_fixture,
    actor,
    page_visibility,
    element_kwargs,
    event,
    expected_status,
):
    """
    An action can only be dispatched by a visitor who can see its element, or
    its page for an action bound to the page itself (`element_kwargs` None). An
    after-login action is also dispatchable when a logged-out visitor can see
    its element, because that visitor is the one who submitted the login form.
    A Baserow account is seen as a logged-out visitor on a published builder,
    whichever app user it sends on the secondary header.
    """

    user, user_token = data_fixture.create_user_and_token()
    draft = data_fixture.create_builder_application(user=user)
    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    user_source = data_fixture.create_local_baserow_table_user_source(
        application=builder, integration=integration, user=user
    )
    user_row = user_source.table.get_model().objects.first()
    setattr(user_row, user_source.role_field.db_column, "member")
    user_row.save()
    page = data_fixture.create_builder_page(
        builder=builder, visibility=Page.VISIBILITY_TYPES(page_visibility)
    )
    element = None
    if element_kwargs is not None:
        element = data_fixture.create_builder_button_element(
            page=page, **element_kwargs
        )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=draft.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Public row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=event, service=service
    )

    headers = {}
    if actor == "user_source":
        external_user = data_fixture.create_user_source_user(
            user_source=user_source, user_id=user_row.id
        )
        headers["HTTP_AUTHORIZATION"] = (
            f"JWT {external_user.get_refresh_token().access_token}"
        )
    elif actor == "baserow_user":
        _, token = data_fixture.create_user_and_token()
        headers["HTTP_AUTHORIZATION"] = f"JWT {token}"
    elif actor == "editor":
        headers["HTTP_AUTHORIZATION"] = f"JWT {user_token}"
    elif actor == "baserow_user_and_user_source":
        _, token = data_fixture.create_user_and_token()
        external_user = data_fixture.create_user_source_user(
            user_source=user_source, user_id=user_row.id
        )
        headers["HTTP_AUTHORIZATION"] = f"JWT {token}"
        headers["HTTP_USERSOURCEAUTHORIZATION"] = (
            f"JWT {external_user.get_refresh_token().access_token}"
        )
    elif actor == "other_builder_user_source":
        other = data_fixture.create_builder_application(workspace=None)
        data_fixture.create_builder_custom_domain(
            builder=data_fixture.create_builder_application(user=user),
            published_to=other,
        )
        other_source = data_fixture.create_local_baserow_table_user_source(
            application=other,
            integration=data_fixture.create_local_baserow_integration(
                application=other, user=user
            ),
            user=user,
        )
        external_user = data_fixture.create_user_source_user(
            user_source=other_source,
            user_id=other_source.table.get_model().objects.first().id,
        )
        headers["HTTP_USERSOURCEAUTHORIZATION"] = (
            f"JWT {external_user.get_refresh_token().access_token}"
        )

    body = {}
    if element is not None:
        # The frontend always sends the action's element along, so the metadata
        # validation must accept it even for a hidden after-login form.
        body["metadata"] = {"data_source": {"element": element.id}}
    url = reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id])
    response = api_client.post(url, body, format="json", **headers)

    assert response.status_code == expected_status, response.json()
    if expected_status == 401:
        assert response.json()["error"] == "PERMISSION_DENIED"
    assert table.get_model().objects.count() == (1 if expected_status == 200 else 0)


@pytest.mark.django_db
@pytest.mark.parametrize("page_visibility", ["all", "logged-in"])
def test_editor_dispatch_on_draft_builder_ignores_element_and_page_visibility(
    api_client, data_fixture, page_visibility
):
    """
    The editor previews every element of the draft builder, so it can dispatch the
    action of an element or a page that is hidden from logged-out visitors.
    """

    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    page = data_fixture.create_builder_page(
        builder=builder, visibility=Page.VISIBILITY_TYPES(page_visibility)
    )
    element = data_fixture.create_builder_button_element(
        page=page, visibility="logged-in"
    )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=builder.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Editor row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, service=service
    )

    url = reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id])
    response = api_client.post(
        url,
        {"metadata": {"data_source": {"element": element.id}}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    assert table.get_model().objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ["anonymous", "baserow_user", "app_user"])
def test_dispatch_on_draft_builder_refuses_everyone_but_its_editors(
    api_client, data_fixture, actor
):
    """
    Only the editors of a draft builder can dispatch its actions, even one of an
    element visible to everyone: a visitor uses the published builder.
    """

    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=builder.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Visitor row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, service=service
    )

    headers = {}
    if actor == "baserow_user":
        _, token = data_fixture.create_user_and_token()
        headers["HTTP_AUTHORIZATION"] = f"JWT {token}"
    elif actor == "app_user":
        user_source = data_fixture.create_local_baserow_table_user_source(
            application=builder, integration=integration, user=user
        )
        app_user = data_fixture.create_user_source_user(
            user_source=user_source,
            user_id=user_source.table.get_model().objects.first().id,
        )
        headers["HTTP_AUTHORIZATION"] = (
            f"JWT {app_user.get_refresh_token().access_token}"
        )

    url = reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id])
    response = api_client.post(
        url,
        {"metadata": {"data_source": {"element": element.id}}},
        format="json",
        **headers,
    )

    assert response.status_code == 401, response.json()
    assert table.get_model().objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("own_element,expected_status", [(True, 200), (False, 400)])
def test_public_dispatch_metadata_element_must_be_the_action_element_or_visible(
    api_client, data_fixture, own_element, expected_status
):
    """
    The element sent in the dispatch metadata is only exempt from the visibility
    check when it is the element of the dispatched action; any other element the
    visitor cannot see is refused.
    """

    user = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=user)
    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    page = data_fixture.create_builder_page(builder=builder)
    button = data_fixture.create_builder_button_element(page=page)
    hidden_element = data_fixture.create_builder_button_element(
        page=page, visibility="logged-in"
    )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=draft.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Public row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button, event=EventTypes.CLICK, service=service
    )
    metadata_element = button if own_element else hidden_element

    url = reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id])
    response = api_client.post(
        url,
        {"metadata": {"data_source": {"element": metadata_element.id}}},
        format="json",
    )

    assert response.status_code == expected_status, response.json()
    if expected_status == 400:
        assert response.json()["error"] == "ERROR_DATA_SOURCE_REFINEMENT_FORBIDDEN"
    assert table.get_model().objects.count() == (1 if expected_status == 200 else 0)


@pytest.mark.django_db
def test_dispatch_current_record_action_when_data_source_is_filtered_by_other_data_source(
    api_client, data_fixture
):
    """
    Narrowing the dispatch to the clicked record must only apply to the
    collection's own data source. A data source read by one of its filter
    formulas belongs to another table, so narrowing it to the same record id
    would make the lookup fail and the collection return no rows.
    """

    user, token = data_fixture.create_user_and_token()
    lookup_table, lookup_fields, lookup_rows = data_fixture.build_table(
        user=user, columns=[("Key", "text")], rows=[["alpha"]]
    )
    table, fields, rows = data_fixture.build_table(
        database=lookup_table.database,
        user=user,
        columns=[("Key", "text"), ("Status", "text")],
        rows=[["alpha", "open"], ["alpha", "open"], ["alpha", "open"]],
    )
    builder = data_fixture.create_builder_application(
        user=user, workspace=lookup_table.database.workspace
    )
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    lookup_data_source = (
        data_fixture.create_builder_local_baserow_list_rows_data_source(
            page=page, integration=integration, table=lookup_table
        )
    )
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, integration=integration, table=table
    )
    lookup = (
        f"get('data_source.{lookup_data_source.id}.0.{lookup_fields[0].db_column}')"
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=data_source.service,
        field=fields[0],
        type="equal",
        value=f"if({lookup},{lookup},'nomatch')",
        value_is_formula=True,
    )
    table_element = data_fixture.create_builder_table_element(
        page=page, data_source=data_source, fields=[]
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table, row_id="get('current_record.id')"
    )
    service.field_mappings.create(field=fields[1], value="'closed'")
    workflow_action = data_fixture.create_local_baserow_update_row_workflow_action(
        page=page, element=table_element, event=EventTypes.CLICK, service=service
    )
    # The clicked row's id does not exist in the lookup table.
    clicked_row = rows[2]
    assert clicked_row.id != lookup_rows[0].id

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.post(
        url,
        {
            "metadata": {
                "current_record": {
                    "index_path": [2],
                    "record_id": clicked_row.id,
                },
                "data_source": {"element": table_element.id},
            }
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    updated_row = table.get_model().objects.get(id=clicked_row.id)
    assert getattr(updated_row, fields[1].db_column) == "closed"


@pytest.mark.django_db
def test_public_dispatch_checks_deactivation_against_the_publishing_workspace(
    api_client, data_fixture
):
    """
    A published builder has no workspace; the action type's deactivation check
    must receive the workspace the builder was published from, not `None`.
    """

    user = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=user)
    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=draft.workspace),
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    element = data_fixture.create_builder_button_element(page=page)
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="'Public row'")
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, service=service
    )
    assert builder.workspace is None

    url = reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id])
    with patch.object(
        CreateRowWorkflowActionType, "raise_if_deactivated", autospec=True
    ) as raise_if_deactivated:
        response = api_client.post(url, {}, format="json")

    assert response.status_code == HTTP_200_OK, response.json()
    raise_if_deactivated.assert_called_once()
    assert raise_if_deactivated.call_args.args[1] == draft.workspace


@pytest.mark.django_db
@pytest.mark.parametrize(
    "active,notes,parent_condition,expected_status",
    [
        # Notes is hidden by its own visibility condition, so it's skipped.
        (False, "", None, HTTP_200_OK),
        # A valid value of a hidden field is still used.
        (False, "Kept", None, HTTP_200_OK),
        # Notes is visible and empty, so the required check still applies.
        (True, "", None, HTTP_400_BAD_REQUEST),
        # Notes is visible and filled in.
        (True, "Some notes", None, HTTP_200_OK),
        # Notes is hidden because its parent container is hidden.
        (True, "", "'false'", HTTP_200_OK),
    ],
)
def test_dispatch_workflow_action_skips_required_check_for_hidden_form_field(
    api_client, data_fixture, active, notes, parent_condition, expected_status
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    database = data_fixture.create_database_application(workspace=builder.workspace)
    table = data_fixture.create_database_table(database=database)
    active_field = data_fixture.create_boolean_field(table=table)
    notes_field = data_fixture.create_long_text_field(table=table)
    page = data_fixture.create_builder_page(user=user, builder=builder)
    form_container = data_fixture.create_builder_form_container_element(page=page)
    active_element = data_fixture.create_builder_checkbox_element(
        page=page,
        reference_element=form_container,
        position=GraphPointPosition.CHILD,
        place_in_container="",
    )
    column = data_fixture.create_builder_column_element(
        page=page,
        reference_element=form_container,
        position=GraphPointPosition.CHILD,
        place_in_container="",
        visibility_condition=parent_condition or "",
    )
    notes_element = data_fixture.create_builder_input_text_element(
        page=page,
        reference_element=column,
        position=GraphPointPosition.CHILD,
        place_in_container="0",
        required=True,
        visibility_condition=f"get('form_data.{active_element.id}')",
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=form_container, event=EventTypes.SUBMIT, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.save()
    service.field_mappings.create(
        field=active_field, value=f"get('form_data.{active_element.id}')"
    )
    service.field_mappings.create(
        field=notes_field, value=f"get('form_data.{notes_element.id}')"
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    payload = {
        "metadata": json.dumps(
            {"form_data": {active_element.id: active, notes_element.id: notes}}
        )
    }
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == expected_status, response.json()
    if expected_status == HTTP_400_BAD_REQUEST:
        assert response.json() == {
            "error": "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT",
            "detail": f'Value error for field "{notes_field.name}": '
            "The value is required",
        }
    else:
        row = table.get_model().objects.get()
        assert (getattr(row, f"field_{notes_field.id}") or "") == notes


@pytest.mark.django_db
def test_dispatch_workflow_action_with_self_referencing_visibility_condition(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    database = data_fixture.create_database_application(workspace=builder.workspace)
    table = data_fixture.create_database_table(database=database)
    field = data_fixture.create_text_field(table=table)
    page = data_fixture.create_builder_page(user=user, builder=builder)
    button_element = data_fixture.create_builder_button_element(page=page)
    input_text_element = data_fixture.create_builder_input_text_element(
        page=page, required=True
    )
    input_text_element.visibility_condition = (
        f"get('form_data.{input_text_element.id}')"
    )
    input_text_element.save()
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button_element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.table = table
    service.save()
    service.field_mappings.create(
        field=field, value=f"get('form_data.{input_text_element.id}')"
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    payload = {"metadata": json.dumps({"form_data": {input_text_element.id: ""}})}
    response = api_client.post(
        url,
        payload,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    # The condition can't be evaluated, so the field is validated as visible.
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT",
        "detail": f'Value error for field "{field.name}": The value is required',
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "logged_in,visibility,role_type,include_role,on_parent,expected_status",
    [
        # Visible to everyone, so the required check applies.
        (False, "all", "allow_all", False, False, HTTP_400_BAD_REQUEST),
        # Only shown to logged-in visitors, and the visitor is anonymous.
        (False, "logged-in", "allow_all", False, False, HTTP_200_OK),
        # Only shown to anonymous visitors, and the visitor is logged in.
        (True, "not-logged", "allow_all", False, False, HTTP_200_OK),
        # Only shown to other roles than the visitor's.
        (True, "logged-in", "disallow_all_except", False, False, HTTP_200_OK),
        (True, "logged-in", "allow_all_except", True, False, HTTP_200_OK),
        # Shown to the visitor's role, so the required check applies.
        (True, "logged-in", "disallow_all_except", True, False, HTTP_400_BAD_REQUEST),
        # Hidden through its parent container.
        (False, "logged-in", "allow_all", False, True, HTTP_200_OK),
    ],
)
def test_dispatch_workflow_action_skips_required_check_for_form_field_hidden_by_role(
    api_client,
    data_fixture,
    logged_in,
    visibility,
    role_type,
    include_role,
    on_parent,
    expected_status,
):
    user = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=user)
    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    table, fields, _ = data_fixture.build_table(
        database=data_fixture.create_database_application(workspace=draft.workspace),
        user=user,
        columns=[("Notes", "text")],
        rows=[],
    )

    headers = {}
    role = None
    if logged_in:
        user_source = data_fixture.create_local_baserow_table_user_source(
            application=builder, integration=integration, user=user
        )
        row = user_source.table.get_model().objects.first()
        external_user = user_source.get_type().get_user(user_source, user_id=row.id)
        role = external_user.role
        headers["HTTP_AUTHORIZATION"] = (
            f"JWT {external_user.get_refresh_token().access_token}"
        )

    visibility_kwargs = {
        "visibility": visibility,
        "role_type": role_type,
        "roles": [role] if include_role else [],
    }
    form_container = data_fixture.create_builder_form_container_element(page=page)
    column = data_fixture.create_builder_column_element(
        page=page,
        reference_element=form_container,
        position=GraphPointPosition.CHILD,
        place_in_container="",
        **(visibility_kwargs if on_parent else {}),
    )
    notes_element = data_fixture.create_builder_input_text_element(
        page=page,
        reference_element=column,
        position=GraphPointPosition.CHILD,
        place_in_container="0",
        required=True,
        **({} if on_parent else visibility_kwargs),
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(
        field=fields[0], value=f"get('form_data.{notes_element.id}')"
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=form_container, event=EventTypes.SUBMIT, service=service
    )

    url = reverse(
        "api:builder:workflow_action:dispatch",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    payload = {"metadata": json.dumps({"form_data": {notes_element.id: ""}})}
    response = api_client.post(url, payload, format="json", **headers)

    assert response.status_code == expected_status, response.json()
    if expected_status == HTTP_400_BAD_REQUEST:
        assert response.json() == {
            "error": "ERROR_SERVICE_INVALID_DISPATCH_CONTEXT_CONTENT",
            "detail": f'Value error for field "{fields[0].name}": '
            "The value is required",
        }
    else:
        assert table.get_model().objects.count() == 1


@pytest.mark.django_db
def test_create_notification_workflow_action_with_markdown_format(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": NotificationWorkflowActionType.type,
            "event": "click",
            "element_id": element.id,
            "title": {"formula": "'**Saved**'", "format": "markdown"},
            "description": {"formula": "'Row created'"},
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["title"] == {
        "formula": "'**Saved**'",
        "mode": "simple",
        "version": "0.1",
        "format": "markdown",
    }
    # A missing format means plain and is never added to the object.
    assert response_json["description"] == {
        "formula": "'Row created'",
        "mode": "simple",
        "version": "0.1",
    }

    workflow_action = NotificationWorkflowAction.objects.get(id=response_json["id"])
    assert workflow_action.title["format"] == "markdown"
    assert "format" not in workflow_action.description


@pytest.mark.django_db
def test_update_notification_workflow_action_drops_plain_format(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page,
        element=element,
        event=EventTypes.CLICK,
        title=BaserowFormulaObject.create(
            formula="'**Saved**'", format=BASEROW_FORMULA_FORMAT_MARKDOWN
        ),
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"title": {"formula": "'Saved'", "format": "plain"}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK, response_json
    assert response_json["title"] == {
        "formula": "'Saved'",
        "mode": "simple",
        "version": "0.1",
    }

    workflow_action.refresh_from_db()
    assert "format" not in workflow_action.title


def _create_mismatched_integration(data_fixture, kind, user, builder):
    """
    Returns an integration a `create_row` workflow action in `builder` must
    refuse: one of another type, or one belonging to another builder.
    """

    if kind == "other_type":
        return data_fixture.create_smtp_integration(application=builder)
    if kind == "other_builder":
        other_builder = data_fixture.create_builder_application(
            workspace=builder.workspace
        )
        return data_fixture.create_local_baserow_integration(
            application=other_builder, authorized_user=user
        )
    # A builder in a workspace the user isn't a member of.
    return data_fixture.create_local_baserow_integration()


@pytest.mark.django_db
@pytest.mark.parametrize("service_kind", ["local_baserow", "ai"])
def test_workflow_action_answers_integration_of_another_application_as_missing(
    api_client, data_fixture, service_kind
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    other_user = data_fixture.create_user()
    other_builder = data_fixture.create_builder_application(user=other_user)
    missing_integration_id = 9999999

    # Besides the integration, the values are ones the type validates through it.
    if service_kind == "local_baserow":
        database = data_fixture.create_database_application(
            workspace=page.builder.workspace
        )
        other_integration = data_fixture.create_local_baserow_integration(
            application=other_builder, authorized_user=other_user
        )
        action_type = CreateRowWorkflowActionType.type
        service_values = {
            "table_id": data_fixture.create_database_table(database=database).id
        }
    else:
        other_integration = IntegrationService().create_integration(
            other_user, AIIntegrationType(), application=other_builder, ai_settings={}
        )
        action_type = "ai_agent"
        service_values = {
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "some-model",
        }

    # An integration of another application is answered like one that doesn't exist.
    for integration_id in [other_integration.id, missing_integration_id]:
        response = api_client.post(
            reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id}),
            {
                "type": action_type,
                "event": "click",
                "element_id": element.id,
                "service": {"integration_id": integration_id, **service_values},
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json() == {
            "error": "ERROR_REQUEST_BODY_VALIDATION",
            "detail": {
                "integration_id": [
                    {
                        "detail": f"The integration with ID {integration_id} does "
                        "not exist.",
                        "code": "invalid_integration",
                    }
                ]
            },
        }
    assert not BuilderWorkflowAction.objects.filter(page=page).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["other_type", "other_builder", "other_workspace"])
def test_create_workflow_action_rejects_mismatched_integration(
    api_client, data_fixture, kind
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    integration = _create_mismatched_integration(data_fixture, kind, user, page.builder)

    url = reverse("api:builder:workflow_action:list", kwargs={"page_id": page.id})
    response = api_client.post(
        url,
        {
            "type": CreateRowWorkflowActionType.type,
            "event": "click",
            "element_id": element.id,
            "service": {"integration_id": integration.id},
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"]["integration_id"][0]["code"] == (
        "invalid_integration"
    )
    assert not BuilderWorkflowAction.objects.filter(page=page).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("has_integration", [True, False])
@pytest.mark.parametrize("kind", ["other_type", "other_builder", "other_workspace"])
def test_update_workflow_action_rejects_mismatched_integration(
    api_client, data_fixture, kind, has_integration
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service
    if not has_integration:
        service.integration = None
        service.save()
    original_integration_id = service.integration_id
    other_integration = _create_mismatched_integration(
        data_fixture, kind, user, page.builder
    )

    url = reverse(
        "api:builder:workflow_action:item",
        kwargs={"workflow_action_id": workflow_action.id},
    )
    response = api_client.patch(
        url,
        {"service": {"integration_id": other_integration.id}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"]["integration_id"][0]["code"] == (
        "invalid_integration"
    )
    service.refresh_from_db()
    assert service.integration_id == original_integration_id


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["other_builder", "other_workspace"])
def test_dispatch_workflow_action_refuses_integration_of_another_application(
    api_client, data_fixture, kind
):
    user, token = data_fixture.create_user_and_token()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    if kind == "other_builder":
        other_builder = data_fixture.create_builder_application(
            workspace=page.builder.workspace
        )
        authorized_user = user
    else:
        # A builder in a workspace the user isn't a member of.
        authorized_user = data_fixture.create_user()
        other_builder = data_fixture.create_builder_application(user=authorized_user)
    integration = data_fixture.create_local_baserow_integration(
        application=other_builder, authorized_user=authorized_user
    )
    table, _, _ = data_fixture.build_table(
        user=authorized_user, columns=[("Name", "text")], rows=[["Secret"]]
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )
    service = workflow_action.service.specific
    service.integration = integration
    service.table = table
    service.save()

    response = api_client.post(
        reverse(
            "api:builder:workflow_action:dispatch",
            kwargs={"workflow_action_id": workflow_action.id},
        ),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
        "detail": "The integration used by this service belongs to another "
        "application.",
    }
    assert table.get_model().objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "model_class",
    [
        NotificationWorkflowAction,
        OpenPageWorkflowAction,
        LogoutWorkflowAction,
        RefreshDataSourceWorkflowAction,
    ],
)
@pytest.mark.parametrize(
    "actor,expected_status,expected_error",
    [
        ("editor", 400, "ERROR_WORKFLOW_ACTION_CANNOT_BE_DISPATCHED"),
        ("anonymous", 401, "PERMISSION_DENIED"),
        ("public_visitor", 400, "ERROR_WORKFLOW_ACTION_CANNOT_BE_DISPATCHED"),
    ],
)
def test_dispatch_workflow_action_without_service(
    api_client, data_fixture, model_class, actor, expected_status, expected_error
):
    """Actions without a service are refused, not crashed on, after permissions."""

    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    if actor == "public_visitor":
        draft = builder
        builder = data_fixture.create_builder_application(workspace=None)
        data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_workflow_action(
        model_class, page=page, element=element, event=EventTypes.CLICK
    )

    headers = {}
    if actor == "editor":
        headers["HTTP_AUTHORIZATION"] = f"JWT {token}"

    response = api_client.post(
        reverse(
            "api:builder:workflow_action:dispatch",
            kwargs={"workflow_action_id": workflow_action.id},
        ),
        {},
        format="json",
        **headers,
    )

    assert response.status_code == expected_status
    assert response.json()["error"] == expected_error
