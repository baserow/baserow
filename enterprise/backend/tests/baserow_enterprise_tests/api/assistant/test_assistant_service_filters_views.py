from unittest.mock import patch
from uuid import uuid4

from django.test import override_settings
from django.urls import reverse

import pytest

from baserow.contrib.integrations.local_baserow.service_filters.state import (
    FilterOperation,
    FilterState,
)
from baserow_enterprise.assistant.exceptions import (
    AssistantModelDisabledError,
    ServiceFilterGenerationFailed,
)
from baserow_enterprise.assistant.messages import list_chat_messages
from baserow_enterprise.assistant.models import AssistantChat
from baserow_enterprise.assistant.service_filters import ServiceFilterRequestResult
from baserow_enterprise.assistant.service_filters.agent import ServiceFilterChanges

VIEWS = "baserow_enterprise.api.assistant.views"


def _data_source(data_fixture, user):
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    return data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=table
    )


def _post(api_client, token, chat_uuid=None, **data):
    return api_client.post(
        reverse("assistant:actions"),
        data={
            "action": data.pop("action", "update_service_filters"),
            "prompt": data.pop("prompt"),
            "parameters": data,
            **({"chat_uuid": str(chat_uuid)} if chat_uuid else {}),
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch("baserow_enterprise.assistant.actions.run_service_filter_request")
def test_service_filters_runs_the_request(
    mock_run, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    data_source = _data_source(enterprise_data_fixture, user)
    mock_run.return_value = ServiceFilterRequestResult(
        target_kind="builder_data_source",
        target_id=data_source.id,
        target_name=data_source.name,
        changed=True,
        summary="Added a filter.",
        state=FilterState("AND", (), ()),
    )

    response = _post(
        api_client,
        token,
        kind="builder_data_source",
        id=data_source.id,
        prompt="Name is the ID page parameter",
    )

    assert response.status_code == 200, response.json()
    assert response.json() == {
        "changed": True,
        "summary": "Added a filter.",
        "result": {},
    }
    args, kwargs = mock_run.call_args
    assert args[1:] == (
        "builder_data_source",
        data_source.id,
        "Name is the ID page parameter",
    )
    # The realtime update must also reach the tab that made the request.
    assert args[0].user.web_socket_id is None
    assert args[0].workspace.id == data_source.page.builder.workspace_id
    assert kwargs["model_profile"] is mock_resolve.return_value
    assert kwargs["table_id"] is None
    mock_check.assert_called_once_with(model_profile=mock_resolve.return_value)

    # The table picked in the editor, not saved yet, is passed on.
    response = _post(
        api_client,
        token,
        kind="builder_data_source",
        id=data_source.id,
        prompt="Only done tasks",
        table_id=42,
    )
    assert response.status_code == 200, response.json()
    assert mock_run.call_args.kwargs["table_id"] == 42


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch("baserow_enterprise.assistant.actions.run_service_filter_request")
def test_service_filters_errors(
    mock_run, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    data_source = _data_source(enterprise_data_fixture, user)

    response = _post(api_client, token, kind="builder_data_source", id=0, prompt="x")
    assert response.status_code == 404
    assert (
        response.json()["error"]
        == "ERROR_ASSISTANT_SERVICE_FILTER_TARGET_DOES_NOT_EXIST"
    )

    other_user, other_token = enterprise_data_fixture.create_user_and_token()
    response = _post(
        api_client,
        other_token,
        kind="builder_data_source",
        id=data_source.id,
        prompt="x",
    )
    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_USER_NOT_IN_GROUP"

    mock_check.side_effect = AssistantModelDisabledError()
    response = _post(
        api_client, token, kind="builder_data_source", id=data_source.id, prompt="x"
    )
    assert response.json()["error"] == "ERROR_ASSISTANT_MODEL_DISABLED"

    mock_check.side_effect = None
    mock_run.side_effect = ServiceFilterGenerationFailed()
    response = _post(
        api_client, token, kind="builder_data_source", id=data_source.id, prompt="x"
    )
    assert response.status_code == 400
    assert (
        response.json()["error"] == "ERROR_ASSISTANT_SERVICE_FILTER_GENERATION_FAILED"
    )

    response = _post(api_client, token, kind="nope", id=data_source.id, prompt="x")
    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        {"action": "unknown", "prompt": "x", "parameters": {}},
        {"action": "update_service_filters", "prompt": "x", "parameters": {}},
        {
            "action": "update_service_filters",
            "prompt": "",
            "parameters": {"kind": "builder_data_source", "id": 1},
        },
    ],
)
@patch("baserow_enterprise.assistant.actions.run_service_filter_request")
def test_assistant_action_rejects_invalid_requests(
    mock_run, api_client, enterprise_data_fixture, body
):
    """Reject unsupported actions and malformed parameters before executing an agent."""
    _, token = enterprise_data_fixture.create_user_and_token()
    response = api_client.post(
        reverse("assistant:actions"),
        data=body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    mock_run.assert_not_called()


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@pytest.mark.undo_redo
@patch("baserow_enterprise.assistant.service_filters.handler.run_service_filter_agent")
def test_follow_up_after_the_selected_table_is_saved(
    generate, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    source = _data_source(enterprise_data_fixture, user)
    service = source.service.specific
    table = service.table
    field = enterprise_data_fixture.create_text_field(table=table, name="Name")
    service.table = None
    service.save(update_fields=["table"])
    generate.side_effect = [
        ServiceFilterChanges(
            operations=[
                FilterOperation(
                    op="add_filter", field_id=field.id, type="contains", value="Davide"
                )
            ],
            summary="Filtered by name.",
        ),
        ServiceFilterChanges(operations=[], summary="Already set."),
    ]
    params = dict(
        kind="builder_data_source",
        id=source.id,
        chat_uuid=uuid4(),
        prompt="Name contains Davide",
    )
    group_id = str(uuid4())
    api_client.credentials(
        HTTP_CLIENTSESSIONID="editor", HTTP_CLIENTUNDOREDOACTIONGROUPID=group_id
    )
    first = _post(api_client, token, **params, table_id=table.id)
    assert first.status_code == 200, first.data
    assert first.data["changed"]
    chat = AssistantChat.objects.get(uuid=params["chat_uuid"])
    assert list_chat_messages(chat)[-1].undo.model_dump() == {
        "group_id": group_id,
        "session_id": "editor",
    }
    service.refresh_from_db()
    assert service.table_id == table.id
    follow_up = _post(api_client, token, **params)
    assert follow_up.status_code == 200, follow_up.data
    assert not follow_up.data["changed"]
    assert list_chat_messages(chat)[-1].undo is None
    assert service.service_filters.get().field_id == field.id
    assert _post(api_client, token, **params, table_id=table.id + 1).status_code == 404
    assert generate.call_count == 2


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch("baserow_enterprise.assistant.service_filters.handler.run_service_filter_agent")
def test_editor_revises_unsaved_filter_draft(
    generate, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    source = _data_source(enterprise_data_fixture, user)
    service = source.service.specific
    field = enterprise_data_fixture.create_text_field(table=service.table, name="Name")
    original = {
        "id": "manual",
        "field": field.id,
        "type": "equal",
        "group": "g",
        "value": {"formula": "  A  ", "mode": "raw"},
    }
    draft = {
        "filters": [original],
        "filter_groups": [{"id": "g", "parent_group": None, "filter_type": "OR"}],
        "filter_type": "AND",
    }
    params = dict(
        action="draft_service_filters",
        kind="builder_data_source",
        id=source.id,
        chat_uuid=uuid4(),
        prompt="Add another condition",
    )
    generate.return_value = ServiceFilterChanges(
        operations=[
            FilterOperation(
                op="add_group",
                group_id="new_group",
                parent_group="g",
                filter_type="AND",
            ),
            FilterOperation(
                op="add_filter",
                field_id=field.id,
                type="contains",
                value="B",
                group="new_group",
            ),
        ],
        summary="Added a condition to the draft.",
    )
    first = _post(api_client, token, **params, draft=draft)
    assert first.status_code == 200, first.data
    assert not first.data["changed"]
    updated = first.data["result"]["draft"]
    assert updated["filters"][0] == original
    original_group, new_group = updated["filter_groups"]
    assert original_group == draft["filter_groups"][0]
    assert new_group["parent_group"] == original_group["id"]
    assert new_group["id"] != "new_group"
    added = updated["filters"][1]
    assert added["group"] == new_group["id"]
    generate.return_value = ServiceFilterChanges(
        operations=[
            FilterOperation(op="update_filter", filter_id=added["id"], value="C")
        ],
        summary="Updated the draft.",
    )
    second = _post(api_client, token, **params, draft=updated)
    assert second.status_code == 200, second.data
    revised = second.data["result"]["draft"]["filters"]
    assert revised[1]["id"] == added["id"]
    assert revised[1]["value"]["formula"] == "C"
    assert not service.service_filters.exists()
    chat = AssistantChat.objects.get(uuid=params["chat_uuid"])
    assert chat.messages.count() == 4
    assert list_chat_messages(chat)[-1].undo is None

    generate.return_value = ServiceFilterChanges(
        operations=[],
        summary="Which name should match?",
        clarification_field_ids=[field.id, -1],
    )
    question = _post(api_client, token, **params, draft=second.data["result"]["draft"])
    assert question.status_code == 200
    assert question.data["result"]["clarification_field_ids"] == [field.id]
    assert question.data["result"]["draft"]["filters"] == revised
    assert not service.service_filters.exists()

    saved = api_client.patch(
        reverse("api:builder:data_source:item", kwargs={"data_source_id": source.id}),
        question.data["result"]["draft"],
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert saved.status_code == 200, saved.data
    added_filter = service.service_filters.get(type="contains")
    assert added_filter.value["formula"] == "C"
    assert (
        added_filter.group.parent_group_id
        == service.service_filters.get(type="equal").group_id
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@patch(f"{VIEWS}.check_lm_ready_or_raise")
@patch(f"{VIEWS}.resolve_assistant_model")
@patch("baserow_enterprise.assistant.service_filters.handler.run_service_filter_agent")
def test_editor_rechecks_conversation_before_applying_filters(
    generate, mock_resolve, mock_check, api_client, enterprise_data_fixture
):
    user, token = enterprise_data_fixture.create_user_and_token()
    source = _data_source(enterprise_data_fixture, user)
    service = source.service.specific
    field = enterprise_data_fixture.create_text_field(table=service.table)
    chat = AssistantChat.objects.create(
        workspace=source.page.builder.workspace,
        user=enterprise_data_fixture.create_user(),
    )
    params = {
        "kind": "builder_data_source",
        "id": source.id,
        "prompt": "Filter by name",
    }
    assert _post(api_client, token, chat_uuid=chat.uuid, **params).status_code == 404
    generate.assert_not_called()

    chat_id = uuid4()
    generate.return_value = ServiceFilterChanges(operations=[], summary="Already set.")
    first = _post(api_client, token, chat_uuid=chat_id, **params)
    assert first.status_code == 200, first.data
    chat = AssistantChat.objects.get(uuid=chat_id)

    def advance_chat(*args, **kwargs):
        chat.messages.create(role="human", content="Newer request")
        return ServiceFilterChanges(
            operations=[
                FilterOperation(
                    op="add_filter", field_id=field.id, type="contains", value="old"
                )
            ],
            summary="Added a filter.",
        )

    generate.side_effect = advance_chat
    response = _post(api_client, token, chat_uuid=chat_id, **params)
    assert response.status_code == 400
    assert response.data["error"] == "ERROR_ASSISTANT_EDITOR_GENERATION_FAILED"
    assert chat.messages.count() == 3
    assert not service.service_filters.exists()
