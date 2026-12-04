from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from baserow_enterprise.api.assistant import views as assistant_views

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("expression", "allow_advanced", "mode"),
    [
        ("concat('Hello ', get('rows.2.title'))", False, "simple"),
        ("upper(get('rows.0.title'))", True, "advanced"),
        ("today()", False, None),
    ],
)
@override_settings(DEBUG=True)
def test_runtime_formula_editor_uses_only_offered_paths(
    api_client, enterprise_data_fixture, expression, allow_advanced, mode
):
    user, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=user)
    attempts = []

    def respond(messages, info):
        assert not info.function_tools
        attempts.append(messages[-1].parts[0])
        return ModelResponse(
            parts=[
                TextPart(expression if len(attempts) > 1 else "get('unavailable.path')")
            ]
        )

    with (
        patch.object(assistant_views, "check_lm_ready_or_raise"),
        patch.object(assistant_views, "resolve_assistant_model") as resolve,
    ):
        profile = resolve.return_value
        profile.create_model.return_value = FunctionModel(respond)
        profile.get_settings.return_value = {}
        response = api_client.post(
            reverse("assistant:actions"),
            {
                "action": "generate_runtime_formula",
                "prompt": "Please update the formula",
                "parameters": {
                    "workspace_id": workspace.id,
                    "draft": {"formula": "'Before'", "mode": "simple"},
                    "allow_advanced": allow_advanced,
                    "references": [
                        {"path": "rows.*.title", "name": "Title", "type": "string"}
                    ],
                },
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert "unavailable.path" in attempts[1].content
    if mode is None:
        assert response.status_code == 400
        return
    assert response.status_code == 200, response.data
    assert response.data["changed"] is False
    assert response.data["result"]["draft"] == {"formula": expression, "mode": mode}
