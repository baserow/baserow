import json
from unittest.mock import patch

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from baserow_enterprise.api.assistant import views


@pytest.mark.django_db
def test_agent_instructions_revise_only_the_supplied_draft(editor):
    table, _, _, post = editor
    draft = {"instructions": "Summarize orders."}
    turns = [{"message": "Help with orders", "summary": "Added a summary."}]

    def respond(messages, info):
        assert not info.function_tools
        request = json.loads(messages[0].parts[0].content)
        assert request["draft"] == draft
        assert request["previous_turns"] == turns
        return ModelResponse(parts=[TextPart("Summarize new orders every week.")])

    with patch.object(views, "resolve_assistant_model") as resolve:
        profile = resolve.return_value
        profile.create_model.return_value = FunctionModel(respond)
        profile.get_settings.return_value = {}
        response = post(
            "generate_agent_instructions",
            prompt="Make it weekly",
            workspace_id=table.database.workspace_id,
            agent_name="Order assistant",
            draft=draft,
            previous_turns=turns,
        )
    assert response.status_code == 200, response.data
    assert response.data["changed"] is False
    assert response.data["result"] == {
        "draft": {"instructions": "Summarize new orders every week."}
    }


@pytest.mark.django_db
def test_agent_instructions_require_workspace_access(editor, enterprise_data_fixture):
    _, _, _, post = editor
    other = enterprise_data_fixture.create_workspace()
    response = post(
        "generate_agent_instructions",
        workspace_id=other.id,
        agent_name="",
        draft={"instructions": ""},
    )
    assert response.status_code == 400, response.data
    assert response.data["error"] == "ERROR_USER_NOT_IN_GROUP"
