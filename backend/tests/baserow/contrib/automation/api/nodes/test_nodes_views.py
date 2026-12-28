from unittest.mock import patch
from uuid import uuid4

from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_202_ACCEPTED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.node_types import (
    CoreInboundEmailTriggerNodeType,
    CorePeriodicTriggerNodeType,
    LocalBaserowRowsCreatedTriggerNodeType,
)
from baserow.core.constants import NOTE_MAX_LEN
from baserow.test_utils.helpers import AnyDict, AnyInt, AnyStr
from tests.baserow.contrib.automation.api.utils import get_api_kwargs

API_URL_BASE = "api:automation:nodes"
API_URL_LIST = f"{API_URL_BASE}:list"
API_URL_ITEM = f"{API_URL_BASE}:item"
API_URL_MOVE = f"{API_URL_BASE}:move"
API_URL_ORDER = f"{API_URL_BASE}:order"
API_URL_DUPLICATE = f"{API_URL_BASE}:duplicate"
API_URL_REPLACE = f"{API_URL_BASE}:replace"
API_URL_SIMULATE_DISPATCH = f"{API_URL_BASE}:simulate_dispatch"
API_URL_UNDO = "api:user:undo"
API_URL_REDO = "api:user:redo"

# The error policy every node is created with. Triggers never fail during a
# run, but they share the columns, so the serializer returns it for them too.
DEFAULT_ERROR_POLICY = {
    "on_failure": "stop",
    "max_retries": 2,
    "retry_condition": {"formula": "", "mode": "simple", "version": "0.1"},
}


@pytest.mark.django_db
def test_create_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    node_before = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow
    )

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})
    response = api_client.post(
        url,
        {
            "type": "local_baserow_update_row",
            "reference_node_id": trigger.id,
            "position": "south",
            "output": "",
        },
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": AnyInt(),
        "label": "",
        "note": "",
        **DEFAULT_ERROR_POLICY,
        "service": AnyDict(),
        "type": "local_baserow_update_row",
        "workflow": workflow.id,
    }

    AutomationNode.objects.get(id=response.json()["id"])

    workflow.refresh_from_db()
    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_create_row": {},
            "local_baserow_rows_created": {"next": {"": ["local_baserow_update_row"]}},
            "local_baserow_update_row": {"next": {"": ["local_baserow_create_row"]}},
        }
    )


@pytest.mark.django_db
def test_create_node_reference_node_invalid(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow_a = data_fixture.create_automation_workflow(user)
    trigger_a = workflow_a.get_trigger()
    workflow_b = data_fixture.create_automation_workflow(user)
    node2_b = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow_b
    )

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow_a.id})

    response = api_client.post(
        url,
        {
            "type": "local_baserow_create_row",
            "reference_node_id": 99999999999,
            "position": "south",
            "output": "",
        },
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_REFERENCE_NODE_INVALID",
        "detail": "The reference node 99999999999 doesn't exist",
    }

    response = api_client.post(
        url,
        {
            "type": "local_baserow_create_row",
            "reference_node_id": node2_b.id,
            "position": "south",
            "output": "",
        },
        **get_api_kwargs(token),
    )
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_REFERENCE_NODE_INVALID",
        "detail": f"The reference node {node2_b.id} doesn't exist",
    }


@pytest.mark.django_db
def test_create_node_invalid_body(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, name="test")

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})
    response = api_client.post(
        url,
        {"foo": "bar"},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "detail": {
            "type": [
                {
                    "code": "required",
                    "error": "This field is required.",
                },
            ],
        },
        "error": "ERROR_REQUEST_BODY_VALIDATION",
    }


@pytest.mark.django_db
def test_create_node_invalid_workflow(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    url = reverse(API_URL_LIST, kwargs={"workflow_id": 0})
    response = api_client.post(
        url,
        {
            "type": "local_baserow_create_row",
            "reference_node_id": 0,
            "position": "south",
            "output": "",
        },
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json() == {
        "detail": "The requested workflow does not exist.",
        "error": "ERROR_AUTOMATION_WORKFLOW_DOES_NOT_EXIST",
    }


@pytest.mark.django_db
def test_create_node_undo_redo(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, name="test")
    assert workflow.automation_workflow_nodes.count() == 1

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})
    api_kwargs = get_api_kwargs(token)

    response = api_client.post(
        url,
        {
            "type": "local_baserow_create_row",
            "reference_node_id": workflow.get_trigger().id,
            "position": "south",
            "output": "",
        },
        **api_kwargs,
    )
    assert response.status_code == HTTP_200_OK

    assert workflow.automation_workflow_nodes.count() == 2

    payload = {
        "scopes": {
            "workspace": workflow.automation.workspace.id,
            "application": workflow.automation.id,
            "root": True,
            "workflow": workflow.id,
        },
    }

    response = api_client.patch(reverse(API_URL_UNDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert workflow.automation_workflow_nodes.count() == 1

    response = api_client.patch(reverse(API_URL_REDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert workflow.automation_workflow_nodes.count() == 2


@pytest.mark.django_db
def test_get_nodes(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    node = data_fixture.create_automation_node(workflow=workflow)

    url = reverse(API_URL_LIST, kwargs={"workflow_id": node.workflow.id})
    response = api_client.get(url, **get_api_kwargs(token))

    assert response.status_code == HTTP_200_OK
    assert response.json() == [
        {
            "id": trigger.id,
            "label": trigger.label,
            "note": "",
            **DEFAULT_ERROR_POLICY,
            "service": AnyDict(),
            "type": "local_baserow_rows_created",
            "workflow": workflow.id,
        },
        {
            "id": node.id,
            "label": node.label,
            "note": "",
            **DEFAULT_ERROR_POLICY,
            "service": AnyDict(),
            "type": "local_baserow_create_row",
            "workflow": node.workflow.id,
        },
    ]


@pytest.mark.django_db
def test_get_nodes_of_a_template_shows_the_fields_of_its_tables(
    api_client, data_fixture
):
    workspace = data_fixture.create_workspace()
    data_fixture.create_template(workspace=workspace)
    table = data_fixture.create_database_table(
        database=data_fixture.create_database_application(workspace=workspace)
    )
    field = data_fixture.create_text_field(table=table, name="Name")
    workflow = data_fixture.create_automation_workflow(
        automation=data_fixture.create_automation_application(workspace=workspace),
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={"table": table},
    )

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})
    response = api_client.get(url)

    assert response.status_code == HTTP_200_OK
    (trigger,) = response.json()
    assert trigger["service"]["table_accessible"] is True
    properties = trigger["service"]["schema"]["items"]["properties"]
    assert properties[f"field_{field.id}"]["title"] == "Name"


@pytest.mark.django_db
def test_get_nodes_with_failed_simulated_dispatch_sample_data(api_client, data_fixture):
    """
    A failed simulated dispatch stores an `{"_error": ...}` sentinel as the
    service's sample data. Listing the workflow's nodes must still work, with a
    `None` schema and the sentinel exposed so the frontend can display it.
    """

    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_core_iterator_action_node(workflow=workflow)
    service = node.service.specific
    service.sample_data = {"_error": "Value error for 'source' property"}
    service.save()

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})
    response = api_client.get(url, **get_api_kwargs(token))

    assert response.status_code == HTTP_200_OK
    iterator_node = next(n for n in response.json() if n["id"] == node.id)
    assert iterator_node["service"]["schema"] is None
    assert iterator_node["service"]["sample_data"] == {
        "_error": "Value error for 'source' property"
    }


@pytest.mark.django_db
def test_get_node_invalid_workflow(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token()

    url = reverse(API_URL_LIST, kwargs={"workflow_id": 999})
    response = api_client.get(url, **get_api_kwargs(token))

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_delete_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    delete_url = reverse(API_URL_ITEM, kwargs={"node_id": node.id})
    response = api_client.delete(delete_url, **get_api_kwargs(token))
    assert response.status_code == HTTP_204_NO_CONTENT


@pytest.mark.django_db
def test_delete_trigger_node_disallowed(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)

    delete_url = reverse(API_URL_ITEM, kwargs={"node_id": trigger.id})
    response = api_client.delete(delete_url, **get_api_kwargs(token))
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_NOT_DELETABLE",
        "detail": "Trigger nodes cannot be deleted if they are followed nodes.",
    }


@pytest.mark.django_db
def test_delete_node_invalid_node(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token()

    api_kwargs = get_api_kwargs(token)
    delete_url = reverse(API_URL_ITEM, kwargs={"node_id": 100})
    response = api_client.delete(delete_url, **api_kwargs)
    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_delete_node_undo_redo(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    api_kwargs = get_api_kwargs(token)
    delete_url = reverse(API_URL_ITEM, kwargs={"node_id": node.id})
    api_client.delete(delete_url, **api_kwargs)
    assert workflow.automation_workflow_nodes.count() == 1

    payload = {
        "scopes": {
            "workspace": workflow.automation.workspace.id,
            "application": workflow.automation.id,
            "root": True,
            "workflow": workflow.id,
        },
    }
    response = api_client.patch(reverse(API_URL_UNDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert workflow.automation_workflow_nodes.count() == 2

    response = api_client.patch(reverse(API_URL_REDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert workflow.automation_workflow_nodes.count() == 1


@pytest.mark.django_db
def test_duplicate_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    action = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, label="To duplicate"
    )

    duplicate_url = reverse(API_URL_DUPLICATE, kwargs={"node_id": action.id})

    response = api_client.post(duplicate_url, **get_api_kwargs(token))

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["id"] != action.id

    workflow.refresh_from_db()

    workflow.assert_reference(
        {
            "0": "local_baserow_rows_created",
            "local_baserow_rows_created": {"next": {"": ["To duplicate"]}},
            "To duplicate": {"next": {"": ["To duplicate-"]}},
            "To duplicate-": {},
        }
    )


@pytest.mark.django_db
def test_duplicate_trigger_node_disallowed(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()

    api_kwargs = get_api_kwargs(token)
    duplicate_url = reverse(API_URL_DUPLICATE, kwargs={"node_id": trigger.id})
    response = api_client.post(duplicate_url, **api_kwargs)
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_TRIGGER_ALREADY_EXISTS",
        "detail": "This workflow already has a trigger",
    }


@pytest.mark.django_db
def test_duplicate_node_invalid_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    api_kwargs = get_api_kwargs(token)
    duplicate_url = reverse(API_URL_DUPLICATE, kwargs={"node_id": 100})
    response = api_client.post(duplicate_url, **api_kwargs)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json() == {
        "detail": "The requested node does not exist.",
        "error": "ERROR_AUTOMATION_NODE_DOES_NOT_EXIST",
    }


@pytest.mark.django_db
def test_update_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    assert node.label == ""

    api_kwargs = get_api_kwargs(token)
    update_url = reverse(API_URL_ITEM, kwargs={"node_id": node.id})
    payload = {"label": "foo", "note": "Why **this** step"}
    response = api_client.patch(update_url, payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": node.id,
        "label": "foo",
        "note": "Why **this** step",
        **DEFAULT_ERROR_POLICY,
        "service": AnyDict(),
        "type": node.get_type().type,
        "workflow": workflow.id,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("service_type", ["", None])
def test_update_node_service_without_type_uses_the_node_service_type(
    api_client, data_fixture, service_type
):
    """
    The node type pins the service type, so a payload that leaves it out, or
    sends it empty, must validate against that type instead of failing on the
    polymorphic serializer.
    """

    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_local_baserow_get_row_action_node(
        user=user, workflow=workflow
    )
    service = {"row_id": "'42'"}
    if service_type is not None:
        service["type"] = service_type

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {"service": service},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["service"]["type"] == "local_baserow_get_row"
    assert response_json["service"]["row_id"]["formula"] == "'42'"


@pytest.mark.django_db
@pytest.mark.parametrize("service_type", ["http_request", "unknown_service_type"])
def test_update_node_service_with_a_type_the_node_does_not_use_is_refused(
    api_client, data_fixture, service_type
):
    """
    A different type would only pick which serializer the values are checked
    against, after which they are applied to the node's own service type and
    silently dropped. It must be refused instead, whether or not it exists.
    """

    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_local_baserow_get_row_action_node(
        user=user, workflow=workflow
    )
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {"service": {"type": service_type, "url": "'http://example.notexist/'"}},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    type_error = response_json["detail"]["service"]["type"][0]
    assert type_error["code"] == "type_mismatch"
    assert service_type in type_error["error"]
    assert "local_baserow_get_row" in type_error["error"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,error",
    [
        (
            "get('foobar.123')",
            "The formula provider 'foobar' used "
            "in 'foobar.123' does not exist in this module.",
        ),
        ("split_part('a-b', '-', 1)", "Unsupported function 'split_part'."),
    ],
)
def test_updating_node_with_invalid_formula_arguments_throws_error(
    api_client, data_fixture, formula, error
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_local_baserow_get_row_action_node(
        user=user, workflow=workflow
    )
    service = node.service.specific
    row_id_before = service.row_id
    service_type = node.service.get_type()
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {"service": {"type": service_type.type, "row_id": formula}},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_REQUEST_BODY_VALIDATION",
        "detail": {
            "service": {
                "row_id": [{"error": error, "code": "invalid_formula_argument"}]
            }
        },
    }
    service.refresh_from_db()
    assert service.row_id == row_id_before


@pytest.mark.django_db
def test_update_http_trigger_node_ignores_uid(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, create_trigger=False)
    node = data_fixture.create_core_http_trigger_node(user=user, workflow=workflow)
    service = node.service
    original_uid = service.uid

    api_kwargs = get_api_kwargs(token)
    update_url = reverse(API_URL_ITEM, kwargs={"node_id": node.id})
    payload = {
        "service": {
            "type": service.get_type().type,
            "uid": str(uuid4()),
            "exclude_get": True,
        }
    }
    response = api_client.patch(update_url, payload, **api_kwargs)

    assert response.status_code == HTTP_200_OK
    assert response.json()["service"]["uid"] == str(original_uid)

    service.refresh_from_db()
    assert service.uid == original_uid
    # A field which is allowed to be updated is still applied.
    assert service.exclude_get is True


@pytest.mark.django_db
def test_update_node_invalid_node(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token()

    api_kwargs = get_api_kwargs(token)
    update_url = reverse(API_URL_ITEM, kwargs={"node_id": 100})
    payload = {"type": "local_baserow_update_row"}
    response = api_client.patch(update_url, payload, **api_kwargs)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json() == {
        "detail": "The requested node does not exist.",
        "error": "ERROR_AUTOMATION_NODE_DOES_NOT_EXIST",
    }


@pytest.mark.django_db
def test_update_node_undo_redo(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    api_kwargs = get_api_kwargs(token)
    update_url = reverse(API_URL_ITEM, kwargs={"node_id": node.id})
    payload = {"label": "foo"}

    response = api_client.patch(update_url, payload, **api_kwargs)

    assert response.status_code == HTTP_200_OK
    assert response.json()["label"] == "foo"

    payload = {
        "scopes": {
            "workspace": workflow.automation.workspace.id,
            "application": workflow.automation.id,
            "root": True,
            "workflow": workflow.id,
        },
    }
    response = api_client.patch(reverse(API_URL_UNDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert node.label == ""

    response = api_client.patch(reverse(API_URL_REDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    node.refresh_from_db()
    assert node.label == "foo"


@pytest.mark.django_db
def test_replace_node_type_with_irreplaceable_type(
    api_client,
    data_fixture,
):
    original_type, irreplaceable_type = [
        "local_baserow_create_row",
        "local_baserow_rows_created",
    ]
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(
        user=user, type=original_type, workflow=workflow
    )
    response = api_client.post(
        reverse(API_URL_REPLACE, kwargs={"node_id": node.id}),
        {"new_type": irreplaceable_type},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_NOT_REPLACEABLE",
        "detail": "Automation nodes can only be updated with a type of the same "
        "category. Triggers cannot be updated with actions, and vice-versa.",
    }


@pytest.mark.django_db
def test_replace_node_type_with_replaceable_type_trigger(
    api_client,
    data_fixture,
):
    original_type, replaceable_type = [
        "local_baserow_rows_created",
        "local_baserow_rows_updated",
    ]
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, trigger_type=original_type)
    trigger = workflow.get_trigger()

    response = api_client.post(
        reverse(API_URL_REPLACE, kwargs={"node_id": trigger.id}),
        {"new_type": replaceable_type},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": AnyInt(),
        "label": "",
        "note": "",
        **DEFAULT_ERROR_POLICY,
        "type": replaceable_type,
        "workflow": workflow.id,
        "service": AnyDict(),
    }


@pytest.mark.django_db
def test_replace_node_type_with_replaceable_type(
    api_client,
    data_fixture,
):
    original_type, replaceable_type = [
        "local_baserow_update_row",
        "local_baserow_delete_row",
    ]
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()
    node = data_fixture.create_automation_node(
        user=user, type=original_type, workflow=workflow
    )

    response = api_client.post(
        reverse(API_URL_REPLACE, kwargs={"node_id": node.id}),
        {"new_type": replaceable_type},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": AnyInt(),
        "label": "",
        "note": "",
        **DEFAULT_ERROR_POLICY,
        "type": replaceable_type,
        "workflow": workflow.id,
        "service": AnyDict(),
    }


@pytest.mark.django_db
def test_create_router_node(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()

    url = reverse(API_URL_LIST, kwargs={"workflow_id": workflow.id})

    response = api_client.post(
        url,
        {
            "type": "router",
            "reference_node_id": trigger.id,
            "position": "south",
            "output": "",
        },
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": AnyInt(),
        "label": "",
        "note": "",
        **DEFAULT_ERROR_POLICY,
        "service": {
            "sample_data": None,
            "context_data": None,
            "context_data_schema": None,
            "default_edge_label": "",
            "edges": [
                {
                    "condition": {"formula": "", "mode": "simple", "version": "0.1"},
                    "label": "Branch",
                    "order": AnyStr(),
                    "uid": AnyStr(),
                },
            ],
            "id": AnyInt(),
            "integration_id": None,
            "schema": {
                "properties": {
                    "edge": {
                        "properties": {
                            "label": {
                                "description": "The label of the branch that matched the condition.",
                                "title": "Label",
                                "type": "string",
                            },
                        },
                        "title": "Branch taken",
                        "type": "object",
                    },
                },
                "title": AnyStr(),
                "type": "object",
            },
            "table_accessible": True,
            "type": "router",
        },
        "type": "router",
        "workflow": workflow.id,
    }


@pytest.mark.django_db
def test_updating_router_node_removing_edge_without_output_allowed(
    api_client,
    data_fixture,
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    service = data_fixture.create_core_router_service(default_edge_label="Default")
    router = data_fixture.create_core_router_action_node(
        workflow=workflow, service=service
    )
    first_edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do this", condition="'true'", skip_output_node=True
    )

    second_edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do that", condition="'true'"
    )

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": router.id}),
        {
            "service": {
                "type": "router",
                "edges": [
                    {
                        "uid": second_edge.uid,
                        "label": second_edge.label,
                        "condition": second_edge.condition,
                    }
                ],
            },
            "type": "router",
        },
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["service"]["edges"] == [
        {
            "uid": str(second_edge.uid),
            "label": second_edge.label,
            "order": "0.00000000000000000000",
            "condition": second_edge.condition,
        }
    ]


@pytest.mark.django_db
def test_updating_router_node_with_edge_removals_when_they_have_output_nodes_disallowed(
    api_client,
    data_fixture,
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    service = data_fixture.create_core_router_service(default_edge_label="Default")
    router = data_fixture.create_core_router_action_node(
        workflow=workflow, service=service
    )
    edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do this", condition="'true'"
    )

    assert (
        workflow.get_graph().get_point_at_position(router, "south", str(edge.uid))
        is not None
    )

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": router.id}),
        {"service": {"edges": [], "type": "router"}, "type": "router"},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_MISCONFIGURED_SERVICE",
        "detail": "One or more branches have been removed from the router node, "
        "but they still point to output nodes. These nodes must be trashed before "
        "the router can be updated.",
    }


@pytest.mark.django_db
def test_updating_router_node_without_service_allowed(
    api_client,
    data_fixture,
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    service = data_fixture.create_core_router_service(default_edge_label="Default")
    router = data_fixture.create_core_router_action_node(
        workflow=workflow, service=service, label="Original"
    )
    edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do this", condition="'true'"
    )

    assert (
        workflow.get_graph().get_point_at_position(router, "south", str(edge.uid))
        is not None
    )

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": router.id}),
        {"label": "Modified"},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["label"] == "Modified"
    assert response_json["service"]["edges"] == [
        {
            "uid": str(edge.uid),
            "label": edge.label,
            "order": AnyStr(),
            "condition": edge.condition,
        }
    ]


@pytest.mark.django_db
def test_deleting_router_node_with_output_nodes_disallowed(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    service = data_fixture.create_core_router_service(default_edge_label="Default")
    router = data_fixture.create_core_router_action_node(
        workflow=workflow, service=service
    )
    edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do this", condition="'true'"
    )

    assert (
        workflow.get_graph().get_point_at_position(router, "south", str(edge.uid))
        is not None
    )

    response = api_client.delete(
        reverse(API_URL_ITEM, kwargs={"node_id": router.id}),
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_NOT_DELETABLE",
        "detail": "Router nodes cannot be deleted if they "
        "have one or more output nodes associated with them.",
    }


@pytest.mark.django_db
def test_replacing_router_node_with_output_nodes_disallowed(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    service = data_fixture.create_core_router_service(default_edge_label="Default")
    router = data_fixture.create_core_router_action_node(
        workflow=workflow, service=service
    )
    edge = data_fixture.create_core_router_service_edge(
        service=service, label="Do this", condition="'true'"
    )

    assert (
        workflow.get_graph().get_point_at_position(router, "south", str(edge.uid))
        is not None
    )

    response = api_client.post(
        reverse(API_URL_REPLACE, kwargs={"node_id": router.id}),
        {"new_type": "local_baserow_create_row"},
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_NOT_REPLACEABLE",
        "detail": "Router nodes cannot be replaced if they "
        "have one or more output nodes associated with them.",
    }


@pytest.mark.django_db
def test_simulate_dispatch_invalid_node(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token()

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": 100})
    payload = {"update_sample_data": False}
    response = api_client.post(url, payload, **api_kwargs)

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json() == {
        "detail": "The requested node does not exist.",
        "error": "ERROR_AUTOMATION_NODE_DOES_NOT_EXIST",
    }


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_trigger_node(
    mock_async_start_workflow, api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()

    # Create a trigger node with service
    table, fields, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[["Blueberry Muffin"]],
    )
    workflow = data_fixture.create_automation_workflow(
        user=user,
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={"table": table},
    )

    trigger_node = workflow.get_trigger()

    assert trigger_node.workflow.simulate_until_node is None

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": trigger_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    workflow = trigger_node.workflow
    workflow.refresh_from_db()

    assert workflow.simulate_until_node_id == trigger_node.id
    mock_async_start_workflow.assert_not_called()


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_email_trigger_node_waits_for_an_email(
    mock_async_start_workflow, api_client, data_fixture
):
    # The email trigger is not immediately dispatchable: testing it must arm
    # the workflow to wait for a message sent to the `test-` address, and must
    # not fabricate sample data in the meantime.
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(
        user=user, trigger_type=CoreInboundEmailTriggerNodeType.type
    )
    trigger_node = workflow.get_trigger()
    assert workflow.simulate_until_node is None

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": trigger_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    workflow.refresh_from_db()
    assert workflow.simulate_until_node_id == trigger_node.id
    mock_async_start_workflow.assert_not_called()
    trigger_node.service.refresh_from_db()
    assert trigger_node.service.specific.sample_data is None


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_trigger_node_immediate_dispatch(
    mock_async_start_workflow, api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(
        user=user, trigger_type=CorePeriodicTriggerNodeType.type
    )

    trigger_node = workflow.get_trigger()

    assert trigger_node.workflow.simulate_until_node is None

    old_imm = trigger_node.service.get_type().can_be_immediately_dispatched
    trigger_node.service.get_type().can_be_immediately_dispatched = lambda s: True

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": trigger_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    workflow = trigger_node.workflow
    workflow.refresh_from_db()

    assert workflow.simulate_until_node_id == trigger_node.id
    # In case of an immediate dispatch we want to trigger immediately the workflow
    mock_async_start_workflow.assert_called_with(workflow, triggered_by=user)

    trigger_node.service.get_type().can_be_immediately_dispatched = old_imm


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_trigger_node_with_sample_data(
    mock_async_start_workflow, api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()

    # Create a trigger node with service
    table, fields, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[["Blueberry Muffin"]],
    )

    workflow = data_fixture.create_automation_workflow(
        user=user,
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
        trigger_service_kwargs={
            "table": table,
            "integration": data_fixture.create_local_baserow_integration(user=user),
        },
    )
    trigger_node = workflow.get_trigger()

    # Initially, the sample_data should be empty
    assert trigger_node.workflow.simulate_until_node is None

    trigger_node.service.sample_data = {"data": {"test": "data"}}
    trigger_node.service.save()

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": trigger_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    workflow = trigger_node.workflow
    workflow.refresh_from_db()

    assert workflow.simulate_until_node_id == trigger_node.id
    # Should be not called as even if the sample data are set, we are simulating the
    # trigger itself so we need to wait for a new event
    mock_async_start_workflow.assert_not_called()


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_action_node(
    mock_async_start_workflow, api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    # Create a trigger node with service
    table_1, _, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[["Pumpkin pie"]],
    )
    workflow = data_fixture.create_automation_workflow(
        user=user,
        trigger_service_kwargs={"table": table_1},
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
    )

    # Create an action node with service
    table_2, fields_2, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )

    action_service = data_fixture.create_local_baserow_upsert_row_service(
        table=table_2,
        integration=data_fixture.create_local_baserow_integration(user=user),
    )
    action_service.field_mappings.create(
        field=fields_2[0],
        value="'A new row'",
    )
    action_node = data_fixture.create_automation_node(
        user=user,
        workflow=workflow,
        type="local_baserow_create_row",
        service=action_service,
    )

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": action_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    # Not called as the trigger is not an immediate trigger
    mock_async_start_workflow.assert_not_called()

    workflow.refresh_from_db()

    assert workflow.simulate_until_node_id == action_node.id


@pytest.mark.django_db()
@patch(
    "baserow.contrib.automation.workflows.service.AutomationWorkflowHandler.async_start_workflow"
)
def test_simulate_dispatch_action_node_with_sample_data(
    mock_async_start_workflow, api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    # Create a trigger node with service
    table_1, _, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[["Pumpkin pie"]],
    )
    workflow = data_fixture.create_automation_workflow(
        user=user,
        trigger_service_kwargs={"table": table_1},
        trigger_type=LocalBaserowRowsCreatedTriggerNodeType.type,
    )

    # Create an action node with service
    table_2, fields_2, _ = data_fixture.build_table(
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )

    action_service = data_fixture.create_local_baserow_upsert_row_service(
        table=table_2,
        integration=data_fixture.create_local_baserow_integration(user=user),
    )
    action_service.field_mappings.create(
        field=fields_2[0],
        value="'A new row'",
    )
    action_node = data_fixture.create_automation_node(
        user=user,
        workflow=workflow,
        type="local_baserow_create_row",
        service=action_service,
    )

    trigger_node = workflow.get_trigger()
    trigger_node.service.sample_data = {"data": {"test": "data"}}
    trigger_node.service.save()

    api_kwargs = get_api_kwargs(token)
    url = reverse(API_URL_SIMULATE_DISPATCH, kwargs={"node_id": action_node.id})
    response = api_client.post(url, **api_kwargs)

    assert response.status_code == HTTP_202_ACCEPTED

    # As the trigger node has sample data we can immediately trigger the workflow
    mock_async_start_workflow.assert_called_with(workflow, triggered_by=user)

    workflow.refresh_from_db()
    assert workflow.simulate_until_node_id == action_node.id


@pytest.mark.django_db
def test_update_periodic_trigger_before_an_interval_is_chosen(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, create_trigger=False)
    node = data_fixture.create_core_periodic_trigger_node(
        user=user, workflow=workflow, service_kwargs={"interval": None}
    )

    payload = {
        "service": {
            "type": "periodic",
            "interval": None,
            "timezone": "Europe/Amsterdam",
            "minute": 0,
            "hour": 0,
            "day_of_week": 0,
            "day_of_month": 1,
        }
    }
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )
    assert response.status_code == HTTP_200_OK, response.json()

    service = node.service.specific
    service.refresh_from_db()
    assert service.timezone == "Europe/Amsterdam"
    assert service.interval is None
    # Still unconfigured, so still not scheduled.
    assert service.next_run_at is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "saved,payload",
    [
        ({"interval": "MINUTE", "minute": 20}, {"minute": 5}),
        ({"interval": "HOUR", "minute": 5}, {"interval": "MINUTE"}),
    ],
)
@patch(
    "baserow.contrib.integrations.core.service_types.settings.INTEGRATIONS_PERIODIC_MINUTE_MIN",
    15,
)
def test_update_periodic_trigger_cant_go_under_minute_minimum_in_two_requests(
    api_client, data_fixture, saved, payload
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, create_trigger=False)
    node = data_fixture.create_core_periodic_trigger_node(
        user=user, workflow=workflow, service_kwargs=saved
    )

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {"service": {"type": "periodic", **payload}},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST, response.json()
    assert response.json()["error"] == "ERROR_AUTOMATION_NODE_MISCONFIGURED_SERVICE"

    service = node.service.specific
    service.refresh_from_db()
    assert service.interval == saved["interval"]
    assert service.minute == saved["minute"]


@pytest.mark.django_db
def test_update_node_error_policy(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)
    retry_condition = {
        "formula": "get('current_node.status_code') = 429",
        "mode": "advanced",
        "version": "0.1",
    }

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {
            "on_failure": "retry",
            "max_retries": 4,
            "retry_condition": retry_condition,
        },
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": node.id,
        "label": "",
        "note": "",
        "on_failure": "retry",
        "max_retries": 4,
        "retry_condition": retry_condition,
        "service": AnyDict(),
        "type": node.get_type().type,
        "workflow": workflow.id,
    }

    node.refresh_from_db()
    assert node.on_failure == "retry"
    assert node.max_retries == 4
    assert node.retry_condition == retry_condition


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload,field,code",
    [
        ({"max_retries": 0}, "max_retries", "min_value"),
        ({"max_retries": 6}, "max_retries", "max_value"),
        ({"on_failure": "skip"}, "on_failure", "invalid_choice"),
        (
            {"retry_condition": "get('foobar.123')"},
            "retry_condition",
            "invalid_formula_argument",
        ),
    ],
)
def test_update_node_error_policy_validation(
    api_client, data_fixture, payload, field, code
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"][field][0]["code"] == code

    node.refresh_from_db()
    assert node.on_failure == "stop"
    assert node.max_retries == 2
    assert node.retry_condition["formula"] == ""


@pytest.mark.django_db
def test_update_trigger_node_ignores_error_policy(api_client, data_fixture):
    """
    Triggers never fail during a run. The fields validate like for any node,
    but a trigger keeps the defaults.
    """

    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    trigger = workflow.get_trigger()

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": trigger.id}),
        {"label": "Rows", "on_failure": "retry", "max_retries": 5},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "id": trigger.id,
        "label": "Rows",
        "note": "",
        **DEFAULT_ERROR_POLICY,
        "service": AnyDict(),
        "type": trigger.get_type().type,
        "workflow": workflow.id,
    }

    trigger.refresh_from_db()
    assert trigger.label == "Rows"
    assert trigger.on_failure == "stop"
    assert trigger.max_retries == 2


@pytest.mark.django_db
def test_update_node_error_policy_undo_redo(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    # The service must use an integration of this automation, otherwise undo
    # fails when it restores the original `service.integration_id`.
    integration = data_fixture.create_local_baserow_integration(
        application=workflow.automation, user=user
    )
    node = data_fixture.create_automation_node(
        user=user, workflow=workflow, service_kwargs={"integration": integration}
    )
    retry_condition = {
        "formula": "get('current_node.status_code') = 429",
        "mode": "advanced",
        "version": "0.1",
    }
    api_kwargs = get_api_kwargs(token)

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {
            "on_failure": "retry",
            "max_retries": 4,
            "retry_condition": retry_condition,
        },
        **api_kwargs,
    )
    assert response.status_code == HTTP_200_OK

    payload = {
        "scopes": {
            "workspace": workflow.automation.workspace.id,
            "application": workflow.automation.id,
            "root": True,
            "workflow": workflow.id,
        },
    }
    response = api_client.patch(reverse(API_URL_UNDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert response.json()["result_code"] == "SUCCESS"
    node.refresh_from_db()
    assert node.on_failure == "stop"
    assert node.max_retries == 2
    assert node.retry_condition["formula"] == ""

    response = api_client.patch(reverse(API_URL_REDO), payload, **api_kwargs)
    assert response.status_code == HTTP_200_OK
    assert response.json()["result_code"] == "SUCCESS"
    node.refresh_from_db()
    assert node.on_failure == "retry"
    assert node.max_retries == 4
    assert node.retry_condition == retry_condition


@pytest.mark.django_db
def test_update_periodic_trigger_with_unknown_timezone_is_a_misconfigured_service(
    api_client, data_fixture
):
    """
    The periodic service type raises the core `ServiceMisconfigured`; the
    Automation API must still answer with its own error code for it.
    """

    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user, create_trigger=False)
    node = data_fixture.create_core_periodic_trigger_node(
        user=user, workflow=workflow, service_kwargs={"interval": None}
    )

    payload = {
        "service": {
            "type": "periodic",
            "timezone": "Middle/Earth",
        }
    }
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_MISCONFIGURED_SERVICE",
        "detail": "The timezone `Middle/Earth` is not a valid timezone.",
    }


@pytest.mark.django_db
def test_update_wait_node_to_the_until_mode(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_core_wait_action_node(user=user, workflow=workflow)

    payload = {
        "service": {
            "type": "wait",
            "mode": "until",
            "until": "'2026-12-25 09:00'",
            "timezone": "Europe/Amsterdam",
        }
    }
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_200_OK
    service = response.json()["service"]
    assert service["mode"] == "until"
    assert service["until"]["formula"] == "'2026-12-25 09:00'"
    assert service["timezone"] == "Europe/Amsterdam"


@pytest.mark.django_db
def test_update_wait_node_with_unknown_timezone_is_a_misconfigured_service(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_core_wait_action_node(user=user, workflow=workflow)

    payload = {
        "service": {
            "type": "wait",
            "mode": "until",
            "timezone": "Middle/Earth",
        }
    }
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_AUTOMATION_NODE_MISCONFIGURED_SERVICE",
        "detail": "The timezone `Middle/Earth` is not a valid timezone.",
    }


@pytest.mark.django_db
def test_update_wait_node_with_unknown_mode(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_core_wait_action_node(user=user, workflow=workflow)

    payload = {"service": {"type": "wait", "mode": "sometimes"}}
    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        payload,
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    service = node.service.specific
    service.refresh_from_db()
    assert service.mode == "duration"


@pytest.mark.django_db
def test_update_node_note_too_long(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user)
    node = data_fixture.create_automation_node(user=user, workflow=workflow)

    response = api_client.patch(
        reverse(API_URL_ITEM, kwargs={"node_id": node.id}),
        {"note": "a" * (NOTE_MAX_LEN + 1)},
        **get_api_kwargs(token),
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    response_json = response.json()
    assert response_json["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response_json["detail"]["note"][0]["code"] == "max_length"
