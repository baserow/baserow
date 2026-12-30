import asyncio
from collections.abc import Callable
from unittest.mock import MagicMock, patch

from django.db import IntegrityError, connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest
from pydantic_ai.models.test import TestModel

from baserow.core.ai_provider.constants import (
    AI_PROVIDER_FEATURE_AI_AGENT,
    AI_PROVIDER_FEATURE_AI_FIELDS,
    AI_PROVIDER_FEATURE_KUMA,
    AI_PROVIDER_FEATURE_MODE_DISABLED,
    AI_PROVIDER_FEATURE_MODE_INHERIT,
    AI_PROVIDER_FEATURE_MODE_LEGACY,
    AI_PROVIDER_FEATURE_MODE_MODEL,
    AI_PROVIDER_MODEL_CAPABILITY_TEXT,
    AI_PROVIDER_MODEL_CAPABILITY_TOOLS,
    AI_PROVIDER_TEST_MAX_TOKENS,
)
from baserow.core.ai_provider.exceptions import (
    AIProviderDoesNotExist,
    AIProviderFeatureModelNotAvailable,
    AIProviderModelDoesNotExist,
    AIProviderModelInUse,
    AIProviderTypeAlreadyConfigured,
    InvalidAIProviderSettings,
)
from baserow.core.ai_provider.handler import (
    AIProviderHandler,
    WorkspaceAIProviderConfig,
)
from baserow.core.ai_provider.models import (
    AIProviderConfig,
    AIProviderFeatureSetting,
    AIProviderModel,
)
from baserow.core.ai_provider.registries import (
    AIProviderModelFeatureType,
    ai_provider_model_feature_type_registry,
)
from baserow.core.ai_provider.resolution import clear_ai_provider_state_cache
from baserow.core.generative_ai.capabilities import (
    ModelTextResponseNotSupportedError,
)
from baserow.core.generative_ai.generative_ai_model_types import (
    GoogleGenerativeAIModelType,
    GroqGenerativeAIModelType,
    MistralGenerativeAIModelType,
    XaiGenerativeAIModelType,
    ZaiGenerativeAIModelType,
)
from baserow.test_utils.helpers import unreadable_secret


@pytest.mark.django_db
def test_create_provider_does_not_misreport_unexpected_integrity_error():
    unexpected_error = IntegrityError("unexpected integrity error")

    with patch.object(
        AIProviderConfig.objects,
        "create",
        side_effect=unexpected_error,
    ):
        with pytest.raises(IntegrityError, match="unexpected integrity error"):
            AIProviderHandler.create_provider("openai", api_key="secret")


@pytest.mark.django_db
def test_create_model_does_not_misreport_unexpected_integrity_error():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    unexpected_error = IntegrityError("unexpected integrity error")

    with patch.object(
        AIProviderModel.objects,
        "create",
        side_effect=unexpected_error,
    ):
        with pytest.raises(IntegrityError, match="unexpected integrity error"):
            AIProviderHandler.create_model(provider, model_identifier="gpt-5.4")


@pytest.mark.django_db
def test_omitted_model_feature_types_remain_available_to_legacy_consumers():
    provider = AIProviderHandler.create_provider(
        "openai",
        api_key="secret",
        models_data=[{"model_identifier": "gpt-5.4"}],
    )

    assert provider.models.get().feature_types == [
        AI_PROVIDER_FEATURE_AI_FIELDS,
        AI_PROVIDER_FEATURE_AI_AGENT,
    ]


@pytest.mark.django_db
def test_orm_model_default_remains_available_to_legacy_consumers():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")

    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5.4"
    )

    assert model.feature_types == [
        AI_PROVIDER_FEATURE_AI_FIELDS,
        AI_PROVIDER_FEATURE_AI_AGENT,
    ]


@pytest.mark.django_db
def test_provider_credentials_are_trimmed_on_create_and_update():
    provider = AIProviderHandler.create_provider("openai", api_key="  secret  ")

    assert provider.api_key == "secret"

    provider = AIProviderHandler.update_provider(provider, api_key="  updated  ")

    assert provider.api_key == "updated"


@pytest.mark.django_db
@pytest.mark.parametrize("stored_key", ["sk-a", unreadable_secret()])
def test_changing_the_address_of_a_provider_requires_its_key_again(stored_key):
    provider = AIProviderConfig.objects.create(
        provider_type="openai",
        api_key=stored_key,
        extra_settings={"base_url": "https://a.example/v1"},
    )
    provider = AIProviderConfig.objects.get(id=provider.id)

    with pytest.raises(InvalidAIProviderSettings, match="api_key"):
        AIProviderHandler.update_provider(
            provider, extra_settings={"base_url": "https://b.example/v1"}
        )

    provider = AIProviderHandler.update_provider(
        provider,
        extra_settings={"base_url": "https://a.example/v1", "organization": "org-1"},
    )
    assert provider.extra_settings["organization"] == "org-1"
    provider = AIProviderHandler.update_provider(
        provider, api_key="sk-b", extra_settings={"base_url": "https://b.example/v1"}
    )
    assert provider.extra_settings["base_url"] == "https://b.example/v1"


@pytest.mark.django_db
def test_the_address_is_compared_with_what_is_stored_now():
    stale = AIProviderConfig.objects.create(
        provider_type="openai",
        api_key="sk-a",
        extra_settings={"base_url": "https://a.example/v1"},
    )
    AIProviderConfig.objects.filter(id=stale.id).update(
        api_key="sk-b", extra_settings={"base_url": "https://b.example/v1"}
    )

    with pytest.raises(InvalidAIProviderSettings, match="api_key"):
        AIProviderHandler.update_provider(stale, extra_settings=stale.extra_settings)

    AIProviderConfig.objects.filter(id=stale.id).delete()
    with pytest.raises(AIProviderDoesNotExist):
        AIProviderHandler.update_provider(stale, is_active=False)


@pytest.mark.django_db
def test_an_address_stored_with_spaces_around_it_is_not_a_changed_one():
    provider = AIProviderConfig.objects.create(
        provider_type="openai",
        api_key="sk-a",
        extra_settings={"base_url": " https://a.example/v1 "},
    )

    provider = AIProviderHandler.update_provider(
        provider, extra_settings=provider.extra_settings
    )

    assert provider.extra_settings["base_url"] == "https://a.example/v1"


@pytest.mark.django_db
def test_a_provider_type_without_api_key_can_change_its_address():
    provider = AIProviderConfig.objects.create(
        provider_type="ollama",
        api_key="never-sent",
        extra_settings={"host": "http://a.example"},
    )

    provider = AIProviderHandler.update_provider(
        provider, extra_settings={"host": "http://b.example"}
    )

    assert provider.extra_settings["host"] == "http://b.example"


@pytest.mark.django_db
@pytest.mark.parametrize("legacy_settings", ["openai", ["openai"], True, 7])
def test_delete_replacement_provider_preserves_malformed_legacy_settings(
    data_fixture, legacy_settings
):
    workspace = data_fixture.create_workspace(
        generative_ai_models_settings=legacy_settings
    )
    provider = AIProviderHandler.create_provider(
        "openai",
        workspace=workspace,
        api_key="replacement-key",
        models_data=[{"model_identifier": "replacement-model"}],
    )
    provider_id = provider.id
    assert provider.models.get().model_identifier == "replacement-model"

    AIProviderHandler.delete_provider(provider)

    assert not AIProviderConfig.objects.filter(id=provider_id).exists()
    assert not AIProviderModel.objects.filter(provider_config_id=provider_id).exists()
    workspace.refresh_from_db()
    assert workspace.generative_ai_models_settings == legacy_settings


@pytest.mark.django_db
def test_delete_provider_clears_only_its_legacy_settings(data_fixture):
    other_provider_settings = {"api_key": "anthropic-key", "models": ["claude"]}
    workspace = data_fixture.create_workspace(
        generative_ai_models_settings={
            "openai": {"api_key": "legacy-key", "models": ["legacy-model"]},
            "anthropic": other_provider_settings,
        }
    )
    provider = AIProviderHandler.create_provider(
        "openai", workspace=workspace, api_key="replacement-key"
    )

    AIProviderHandler.delete_provider(provider)

    workspace.refresh_from_db()
    assert workspace.generative_ai_models_settings == {
        "anthropic": other_provider_settings
    }
    assert not AIProviderConfig.objects.filter(workspace=workspace).exists()


@pytest.mark.django_db
def test_update_model_does_not_misreport_unexpected_integrity_error():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5.4"
    )
    unexpected_error = IntegrityError("unexpected integrity error")

    with patch.object(model, "save", side_effect=unexpected_error):
        with pytest.raises(IntegrityError, match="unexpected integrity error"):
            AIProviderHandler.update_model(model, model_identifier="gpt-5.4-mini")


def test_test_error_sanitization_redacts_overlapping_secrets_longest_first():
    message = AIProviderHandler.sanitize_test_error(
        Exception("failed with secret-token and secret"),
        ["secret", "secret-token", "", "secret-token"],
    )

    assert message == "failed with [redacted] and [redacted]"
    assert "token" not in message


def test_test_error_sanitization_ignores_empty_secrets_and_truncates():
    message = AIProviderHandler.sanitize_test_error(
        Exception("x" * 1001),
        [""],
    )

    assert message == "x" * 1000


def test_secret_values_ignores_non_string_extra_settings():
    values = AIProviderHandler.secret_values(
        "api-key",
        {
            "host": "secret-host",
            "timeout": 30,
            "enabled": True,
            "options": {"secret": "nested-secret"},
        },
    )

    assert values == ["api-key", "secret-host"]


@pytest.mark.django_db
def test_provider_type_is_unique_per_instance_or_workspace(data_fixture):
    workspace_a = data_fixture.create_workspace()
    workspace_b = data_fixture.create_workspace()

    instance_provider = AIProviderHandler.create_provider(
        "openai", api_key="instance-key"
    )
    workspace_a_provider = AIProviderHandler.create_provider(
        "openai", api_key="workspace-a-key", workspace=workspace_a
    )
    workspace_b_provider = AIProviderHandler.create_provider(
        "openai", api_key="workspace-b-key", workspace=workspace_b
    )

    assert instance_provider.workspace_id is None
    assert workspace_a_provider.workspace_id == workspace_a.id
    assert workspace_b_provider.workspace_id == workspace_b.id
    with pytest.raises(AIProviderTypeAlreadyConfigured):
        AIProviderHandler.create_provider(
            "openai", api_key="duplicate-key", workspace=workspace_a
        )


@pytest.mark.django_db
def test_workspace_provider_list_uses_an_explicit_scoped_representation(data_fixture):
    workspace = data_fixture.create_workspace()
    provider = AIProviderHandler.create_provider(
        "openai",
        api_key="instance-key",
        extra_settings={"base_url": "https://instance.example"},
        models_data=[{"model_identifier": "gpt-5.6"}],
    )

    scoped_provider = AIProviderHandler.list_providers(workspace)[0]

    assert isinstance(scoped_provider, WorkspaceAIProviderConfig)
    assert scoped_provider.id == provider.id
    assert scoped_provider.extra_settings == {}
    assert scoped_provider.is_active is True
    assert scoped_provider.workspace_enabled is True
    assert scoped_provider.read_only is True
    assert [model.model_identifier for model in scoped_provider.models] == ["gpt-5.6"]
    assert not hasattr(provider, "workspace_enabled")


@pytest.mark.django_db
def test_models_require_their_own_provider_credentials(data_fixture):
    workspace = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="openai",
        api_key="",
    )

    with pytest.raises(InvalidAIProviderSettings) as exc_info:
        AIProviderHandler.create_model(
            provider, model_identifier="expensive-workspace-model"
        )

    assert "api_key" in exc_info.value.errors

    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="existing-workspace-model",
    )
    with pytest.raises(InvalidAIProviderSettings) as exc_info:
        AIProviderHandler.update_model(
            model, model_identifier="expensive-workspace-model"
        )

    assert "api_key" in exc_info.value.errors


@pytest.mark.django_db
def test_changing_provider_connection_clears_stale_model_test_results():
    provider = AIProviderConfig.objects.create(
        provider_type="openai",
        api_key="old-key",
        extra_settings={"organization": "old-org"},
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="test-model",
        last_test_at=timezone.now(),
        last_test_status=AIProviderModel.TestStatus.SUCCESS,
        last_test_error="",
        last_test_capabilities={
            AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
                "status": AIProviderModel.TestStatus.SUCCESS,
                "error": "",
            }
        },
    )

    AIProviderHandler.update_provider(
        provider,
        api_key="new-key",
        extra_settings={"organization": "new-org"},
    )

    model.refresh_from_db()
    assert model.last_test_at is None
    assert model.last_test_status is None
    assert model.last_test_error == ""
    assert model.last_test_capabilities == {}


@pytest.mark.django_db
def test_changing_model_identifier_clears_stale_test_result():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="key")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="old-model",
        last_test_at=timezone.now(),
        last_test_status=AIProviderModel.TestStatus.FAILURE,
        last_test_error="Old failure",
        last_test_capabilities={
            AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
                "status": AIProviderModel.TestStatus.FAILURE,
                "error": "Old failure",
            }
        },
    )

    model = AIProviderHandler.update_model(model, model_identifier="new-model")

    assert model.last_test_at is None
    assert model.last_test_status is None
    assert model.last_test_error == ""
    assert model.last_test_capabilities == {}


@pytest.mark.django_db
def test_changing_model_features_clears_stale_test_result():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="key")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="model",
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
        last_test_at=timezone.now(),
        last_test_status=AIProviderModel.TestStatus.SUCCESS,
        last_test_capabilities={
            AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
                "status": AIProviderModel.TestStatus.SUCCESS,
                "error": "",
            }
        },
    )

    model = AIProviderHandler.update_model(
        model,
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS, AI_PROVIDER_FEATURE_KUMA],
    )

    assert model.last_test_at is None
    assert model.last_test_status is None
    assert model.last_test_error == ""
    assert model.last_test_capabilities == {}


def test_text_and_tools_probe_requires_a_real_tool_call():
    model_type = MistralGenerativeAIModelType()

    with patch.object(
        model_type,
        "get_ai_model",
        return_value=TestModel(call_tools=[], custom_output_text="OK"),
    ):
        results = AIProviderHandler._test_text_and_tools(
            model_type,
            "model",
            settings_override={},
            secret_values=[],
        )

    assert results == {
        AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        },
        AI_PROVIDER_MODEL_CAPABILITY_TOOLS: {
            "status": AIProviderModel.TestStatus.FAILURE,
            "error": "The model did not call the compatibility test tool.",
        },
    }


def test_text_and_tools_probe_passes_when_the_model_calls_the_tool():
    model_type = MistralGenerativeAIModelType()

    with patch.object(
        model_type,
        "get_ai_model",
        return_value=TestModel(call_tools="all"),
    ):
        results = AIProviderHandler._test_text_and_tools(
            model_type,
            "model",
            settings_override={},
            secret_values=[],
        )

    assert results == {
        AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        },
        AI_PROVIDER_MODEL_CAPABILITY_TOOLS: {
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        },
    }


def test_both_probes_share_one_token_budget():
    model_type = MistralGenerativeAIModelType()
    text_budget = {}

    def capture_prompt(*args, model_settings_override=None, **kwargs):
        text_budget.update(model_settings_override or {})
        return "OK"

    with patch.object(model_type, "prompt", side_effect=capture_prompt):
        AIProviderHandler._test_text(
            model_type, "model", settings_override={}, secret_values=[]
        )

    tool_budget = {}

    def capture_tool_probe(model, max_tokens=None, **kwargs):
        tool_budget["max_tokens"] = max_tokens

    with (
        patch.object(model_type, "get_ai_model", return_value=TestModel()),
        patch(
            "baserow.core.ai_provider.handler.test_model_text_and_tool_calling",
            side_effect=capture_tool_probe,
        ),
    ):
        AIProviderHandler._test_text_and_tools(
            model_type, "model", settings_override={}, secret_values=[]
        )

    # A budget that only fits a short answer fails reasoning models before they emit
    # any content, so an AI-fields-only model must not be probed more tightly than a
    # Kuma one.
    assert text_budget["max_tokens"] == AI_PROVIDER_TEST_MAX_TOKENS
    assert tool_budget["max_tokens"] == AI_PROVIDER_TEST_MAX_TOKENS


def test_text_probe_deadline_cancels_the_request_and_closes_the_model(monkeypatch):
    events = []

    class SlowModel(TestModel):
        async def request(self, *args, **kwargs):
            try:
                # Model settings cannot bound a provider's retry sleep.
                await asyncio.sleep(2)
            except asyncio.CancelledError:
                events.append("cancelled")
                raise
            return await super().request(*args, **kwargs)

        async def __aexit__(self, *args):
            events.append("closed")
            return await super().__aexit__(*args)

    monkeypatch.setattr(
        "baserow.core.ai_provider.handler.AI_PROVIDER_TEST_TIMEOUT_SECONDS", 1
    )
    model_type = MistralGenerativeAIModelType()
    with patch.object(
        model_type,
        "get_ai_model",
        return_value=SlowModel(call_tools=[], custom_output_text="OK"),
    ):
        result = AIProviderHandler._test_text(
            model_type, "model", settings_override={}, secret_values=[]
        )

    assert result == {
        "status": AIProviderModel.TestStatus.FAILURE,
        "error": "The AI request timed out after 1 seconds.",
    }
    assert events == ["cancelled", "closed"]


def test_model_test_derives_each_feature_result_from_shared_capabilities():
    capability_results = {
        AI_PROVIDER_MODEL_CAPABILITY_TEXT: {
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        },
        AI_PROVIDER_MODEL_CAPABILITY_TOOLS: {
            "status": AIProviderModel.TestStatus.FAILURE,
            "error": "Tool calling is unavailable.",
        },
    }

    with patch.object(
        AIProviderHandler,
        "_test_text_and_tools",
        return_value=capability_results,
    ) as test_text_and_tools:
        result = AIProviderHandler._test_model(
            "mistral",
            "model",
            settings_override={"api_key": "secret", "models": ["model"]},
            secret_values=["secret"],
            model_id=1,
            feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS, AI_PROVIDER_FEATURE_KUMA],
        )

    test_text_and_tools.assert_called_once()
    assert result["status"] == AIProviderModel.TestStatus.FAILURE
    assert result["error"] == "Tool calling is unavailable."
    assert result["feature_results"] == [
        {
            "feature_type": AI_PROVIDER_FEATURE_AI_FIELDS,
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        },
        {
            "feature_type": AI_PROVIDER_FEATURE_KUMA,
            "status": AIProviderModel.TestStatus.FAILURE,
            "error": "Tool calling is unavailable.",
        },
    ]


def test_model_test_treats_an_unregistered_persisted_feature_as_text_only(
    monkeypatch,
):
    monkeypatch.setattr(ai_provider_model_feature_type_registry, "registry", {})
    capability_result = {
        "status": AIProviderModel.TestStatus.SUCCESS,
        "error": "",
    }

    with patch.object(
        AIProviderHandler,
        "_test_text",
        return_value=capability_result,
    ) as test_text:
        result = AIProviderHandler._test_model(
            "mistral",
            "model",
            settings_override={"api_key": "secret", "models": ["model"]},
            secret_values=["secret"],
            model_id=1,
            feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
        )

    test_text.assert_called_once()
    assert result["status"] == AIProviderModel.TestStatus.SUCCESS
    assert result["feature_results"] == [
        {
            "feature_type": AI_PROVIDER_FEATURE_AI_FIELDS,
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        }
    ]


@pytest.mark.parametrize(
    ("provider_type", "model_identifier", "model_type_class"),
    [
        ("google", "gemini-2.5-flash", GoogleGenerativeAIModelType),
        ("groq", "openai/gpt-oss-120b", GroqGenerativeAIModelType),
        ("xai", "grok-4.3", XaiGenerativeAIModelType),
        ("zai", "glm-5.2", ZaiGenerativeAIModelType),
    ],
)
def test_database_only_provider_models_run_the_kuma_tool_compatibility_probe(
    provider_type, model_identifier, model_type_class
):
    settings_override = {
        "api_key": f"{provider_type}-key",
        "models": [model_identifier],
    }
    with patch.object(
        model_type_class,
        "get_ai_model",
        return_value=TestModel(call_tools="all"),
    ) as get_ai_model:
        result = AIProviderHandler._test_model(
            provider_type,
            model_identifier,
            settings_override=settings_override,
            secret_values=[settings_override["api_key"]],
            model_id=1,
            feature_types=[AI_PROVIDER_FEATURE_KUMA],
        )

    get_ai_model.assert_called_once_with(
        model_identifier,
        settings_override=settings_override,
    )
    assert result["status"] == AIProviderModel.TestStatus.SUCCESS
    assert result["feature_results"] == [
        {
            "feature_type": AI_PROVIDER_FEATURE_KUMA,
            "status": AIProviderModel.TestStatus.SUCCESS,
            "error": "",
        }
    ]


@pytest.mark.django_db
def test_model_test_uses_a_complete_provider_settings_override(data_fixture):
    workspace = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="openai",
        api_key="workspace-key",
        extra_settings={"organization": "workspace-org"},
    )
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="workspace-model"
    )
    result = {
        "model_id": model.id,
        "status": "success",
        "error": "",
        "tested_at": timezone.now(),
        "capability_results": {
            AI_PROVIDER_MODEL_CAPABILITY_TEXT: {"status": "success", "error": ""}
        },
        "feature_results": [
            {
                "feature_type": AI_PROVIDER_FEATURE_AI_FIELDS,
                "status": "success",
                "error": "",
            }
        ],
    }

    with patch.object(AIProviderHandler, "_test_model", return_value=result) as test:
        AIProviderHandler.test_models([model])

    assert test.call_args.args[2] == {
        "api_key": "workspace-key",
        "models": ["workspace-model"],
        "organization": "workspace-org",
        "base_url": None,
    }


@pytest.mark.django_db
def test_kuma_model_selection_inherits_overrides_and_disables(data_fixture):
    workspace = data_fixture.create_workspace()
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    workspace_provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="anthropic",
        api_key="workspace-key",
    )
    workspace_model = AIProviderModel.objects.create(
        provider_config=workspace_provider,
        model_identifier="workspace-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )

    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        model=instance_model,
    )
    inherited = AIProviderHandler.list_feature_settings(workspace)[0]
    assert inherited["mode"] == AI_PROVIDER_FEATURE_MODE_INHERIT
    assert inherited["state"] == "inherited"
    assert inherited["model"] == instance_model

    overridden = AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        workspace=workspace,
        model=workspace_model,
    )
    assert overridden["state"] == "overridden"
    assert overridden["model"] == workspace_model

    disabled = AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_DISABLED,
        workspace=workspace,
    )
    assert disabled["state"] == "disabled"
    assert disabled["model"] is None

    inherited_again = AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_INHERIT,
        workspace=workspace,
    )
    assert inherited_again["state"] == "inherited"
    assert inherited_again["model"] == instance_model

    legacy_again = AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_LEGACY,
    )
    assert legacy_again["mode"] == AI_PROVIDER_FEATURE_MODE_LEGACY
    assert legacy_again["state"] == "unconfigured"
    assert not AIProviderFeatureSetting.objects.filter(workspace__isnull=True).exists()


@pytest.mark.django_db
def test_inherited_state_follows_the_instance_selection_not_workspace_switch_offs(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )

    unconfigured = AIProviderHandler.list_feature_settings(workspace)[0]
    assert unconfigured["inherited_state"] == "unconfigured"

    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        model=instance_model,
    )
    configured = AIProviderHandler.list_feature_settings(workspace)[0]
    assert configured["inherited_state"] == "configured"
    assert configured["inherited_model"] == instance_model

    AIProviderHandler.set_workspace_provider_enabled(
        workspace, instance_provider, False
    )
    switched_off = AIProviderHandler.list_feature_settings(workspace)[0]
    assert switched_off["inherited_state"] == "configured"
    assert switched_off["inherited_model"] == instance_model

    AIProviderModel.objects.filter(id=instance_model.id).update(is_enabled=False)
    clear_ai_provider_state_cache()
    assert (
        AIProviderHandler.list_feature_settings(workspace)[0]["inherited_state"]
        == "invalid"
    )
    assert AIProviderHandler.list_feature_settings()[0]["state"] == "invalid"

    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_DISABLED,
    )
    assert (
        AIProviderHandler.list_feature_settings(workspace)[0]["inherited_state"]
        == "disabled"
    )
    assert AIProviderHandler.list_feature_settings()[0]["inherited_state"] is None


@pytest.mark.django_db
def test_switch_off_keeps_inherited_kuma_but_rejects_explicit_instance_selection(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        model=instance_model,
    )

    AIProviderHandler.set_workspace_provider_enabled(
        workspace, instance_provider, False
    )

    inherited = AIProviderHandler.list_feature_settings(workspace)[0]
    assert inherited["state"] == "inherited"
    assert inherited["model"] == instance_model
    with pytest.raises(AIProviderFeatureModelNotAvailable):
        AIProviderHandler.update_feature_setting(
            AI_PROVIDER_FEATURE_KUMA,
            AI_PROVIDER_FEATURE_MODE_MODEL,
            workspace=workspace,
            model=instance_model,
        )

    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_DISABLED,
        workspace=workspace,
    )
    inherited_again = AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_INHERIT,
        workspace=workspace,
    )
    assert inherited_again["state"] == "inherited"
    assert inherited_again["model"] == instance_model


@pytest.mark.django_db
def test_workspace_disabled_kuma_stays_disabled_when_instance_provider_is_switched_off(
    data_fixture, settings
):
    settings.BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL = "openai:legacy-model"
    workspace = data_fixture.create_workspace()
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_DISABLED,
        workspace=workspace,
    )
    AIProviderHandler.set_workspace_provider_enabled(
        workspace, instance_provider, False
    )
    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        model=instance_model,
    )

    kuma = AIProviderHandler.list_feature_settings(workspace)[0]
    assert kuma["mode"] == AI_PROVIDER_FEATURE_MODE_DISABLED
    assert kuma["state"] == "disabled"
    assert kuma["model"] is None
    assert kuma["inherited_state"] == "configured"
    assert kuma["inherited_model"] == instance_model
    availability = ai_provider_model_feature_type_registry.get_workspace_availability(
        workspace
    )
    assert availability[AI_PROVIDER_FEATURE_KUMA] == {
        "is_enabled": False,
        "state": "disabled",
    }


@pytest.mark.django_db
def test_in_use_error_names_the_model_an_explicit_workspace_selection_uses(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        workspace=workspace,
        model=instance_model,
    )

    with pytest.raises(AIProviderModelInUse) as exc_info:
        AIProviderHandler.set_workspace_provider_enabled(
            workspace, instance_provider, False
        )

    assert exc_info.value.model_identifier == "instance-model"
    assert exc_info.value.feature_types == [AI_PROVIDER_FEATURE_KUMA]


@pytest.mark.django_db
def test_selected_feature_model_cannot_be_made_unusable():
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="kuma-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    unavailable_model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="ai-field-only-model",
        feature_types=["ai_fields"],
    )

    with pytest.raises(AIProviderFeatureModelNotAvailable):
        AIProviderHandler.update_feature_setting(
            AI_PROVIDER_FEATURE_KUMA,
            AI_PROVIDER_FEATURE_MODE_MODEL,
            model=unavailable_model,
        )

    AIProviderHandler.update_feature_setting(
        AI_PROVIDER_FEATURE_KUMA,
        AI_PROVIDER_FEATURE_MODE_MODEL,
        model=model,
    )

    with pytest.raises(AIProviderModelInUse):
        AIProviderHandler.update_model(model, is_enabled=False)
    with pytest.raises(AIProviderModelInUse):
        AIProviderHandler.update_model(model, feature_types=[])
    with pytest.raises(AIProviderModelInUse):
        AIProviderHandler.delete_model(model)
    with pytest.raises(AIProviderModelInUse):
        AIProviderHandler.delete_provider(provider)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mutation",
    [
        "disable_model",
        "remove_model_feature",
        "delete_model",
        "disable_provider",
        "delete_provider",
    ],
)
def test_orphaned_optional_feature_selection_does_not_block_mutation(mutation):
    removed_feature_type = "removed_optional_feature"
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="optional-feature-model",
        feature_types=[removed_feature_type],
    )
    setting = AIProviderFeatureSetting.objects.create(
        feature_type=removed_feature_type,
        model=model,
        is_enabled=True,
    )

    if mutation == "disable_model":
        AIProviderHandler.update_model(model, is_enabled=False)
    elif mutation == "remove_model_feature":
        AIProviderHandler.update_model(model, feature_types=[])
    elif mutation == "delete_model":
        AIProviderHandler.delete_model(model)
    elif mutation == "disable_provider":
        AIProviderHandler.update_provider(provider, is_active=False)
    else:
        AIProviderHandler.delete_provider(provider)

    setting_exists = AIProviderFeatureSetting.objects.filter(id=setting.id).exists()
    if mutation in {"delete_model", "delete_provider"}:
        assert not setting_exists
    else:
        assert setting_exists


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("deleted_object", "expected_exception"),
    [
        ("model", AIProviderModelDoesNotExist),
        ("provider", AIProviderDoesNotExist),
    ],
)
def test_feature_selection_with_stale_model_raises_domain_error(
    deleted_object, expected_exception
):
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="kuma-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    model.provider_config = provider
    if deleted_object == "model":
        AIProviderModel.objects.filter(id=model.id).delete()
    else:
        AIProviderConfig.objects.filter(id=provider.id).delete()

    with pytest.raises(expected_exception):
        AIProviderHandler.update_feature_setting(
            AI_PROVIDER_FEATURE_KUMA,
            AI_PROVIDER_FEATURE_MODE_MODEL,
            model=model,
        )


def test_tool_capability_failure_redacts_secrets_from_the_reported_error():
    """
    Both capability errors reach the admin UI, so neither may carry a credential
    the provider echoed back in its exception message.
    """

    model_type = MagicMock()
    model_type.get_ai_model.return_value = MagicMock()

    with patch(
        "baserow.core.ai_provider.handler.test_model_text_and_tool_calling",
        side_effect=ModelTextResponseNotSupportedError(
            "connection to https://api.example.com?key=super-secret failed",
            tool_called=False,
        ),
    ):
        results = AIProviderHandler._test_text_and_tools(
            model_type,
            "model",
            settings_override={"api_key": "super-secret", "models": ["model"]},
            secret_values=["super-secret"],
        )

    for capability in (
        AI_PROVIDER_MODEL_CAPABILITY_TEXT,
        AI_PROVIDER_MODEL_CAPABILITY_TOOLS,
    ):
        assert results[capability]["status"] == AIProviderModel.TestStatus.FAILURE
        assert "super-secret" not in results[capability]["error"]
        assert "[redacted]" in results[capability]["error"]


@pytest.mark.django_db
def test_in_use_error_pairs_the_named_model_with_only_its_own_features(monkeypatch):
    """
    One provider can serve two features through two different models; the reported
    features must be the ones actually using the reported model.
    """

    class FirstFeatureType(AIProviderModelFeatureType):
        type = "first_feature"
        supports_default_model = True

    class SecondFeatureType(AIProviderModelFeatureType):
        type = "second_feature"
        supports_default_model = True

    monkeypatch.setattr(
        ai_provider_model_feature_type_registry,
        "registry",
        {
            "first_feature": FirstFeatureType(),
            "second_feature": SecondFeatureType(),
        },
    )
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    first_model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="first-model",
        feature_types=["first_feature"],
    )
    second_model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="second-model",
        feature_types=["second_feature"],
    )
    AIProviderHandler.update_feature_setting(
        "first_feature", AI_PROVIDER_FEATURE_MODE_MODEL, model=first_model
    )
    AIProviderHandler.update_feature_setting(
        "second_feature", AI_PROVIDER_FEATURE_MODE_MODEL, model=second_model
    )

    with pytest.raises(AIProviderModelInUse) as exc_info:
        AIProviderHandler.delete_provider(provider)

    assert exc_info.value.model_identifier == "first-model"
    assert exc_info.value.feature_types == ["first_feature"]
    assert second_model.id


def _select_model_for_kuma_in_new_workspaces(
    data_fixture, model: AIProviderModel, count: int
) -> None:
    for _ in range(count):
        AIProviderFeatureSetting.objects.create(
            workspace=data_fixture.create_workspace(),
            feature_type=AI_PROVIDER_FEATURE_KUMA,
            model=model,
            is_enabled=True,
        )


def _run_refused_mutation(
    mutation: Callable[[], object],
) -> tuple[AIProviderModelInUse, int, int]:
    feature_setting_rows_read = []

    def count_feature_setting_rows(
        execute: Callable, sql: str, params: object, many: bool, context: dict
    ) -> object:
        result = execute(sql, params, many, context)
        if sql.startswith("SELECT") and '"core_aiproviderfeaturesetting"' in sql:
            feature_setting_rows_read.append(context["cursor"].rowcount)
        return result

    with (
        CaptureQueriesContext(connection) as queries,
        connection.execute_wrapper(count_feature_setting_rows),
        pytest.raises(AIProviderModelInUse) as exc_info,
    ):
        mutation()
    return (
        exc_info.value,
        len(queries.captured_queries),
        sum(feature_setting_rows_read),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mutation",
    ["disable_provider", "delete_provider", "disable_model", "delete_model"],
)
def test_instance_in_use_guard_does_not_scale_with_selecting_workspaces(
    data_fixture, mutation
):
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="kuma-model",
        feature_types=[AI_PROVIDER_FEATURE_KUMA],
    )
    mutations = {
        "disable_provider": lambda: AIProviderHandler.update_provider(
            provider, is_active=False
        ),
        "delete_provider": lambda: AIProviderHandler.delete_provider(provider),
        "disable_model": lambda: AIProviderHandler.update_model(
            model, is_enabled=False
        ),
        "delete_model": lambda: AIProviderHandler.delete_model(model),
    }

    _select_model_for_kuma_in_new_workspaces(data_fixture, model, 1)
    one_error, one_queries, one_rows = _run_refused_mutation(mutations[mutation])
    _select_model_for_kuma_in_new_workspaces(data_fixture, model, 4)
    five_error, five_queries, five_rows = _run_refused_mutation(mutations[mutation])

    for error in (one_error, five_error):
        assert error.model_identifier == "kuma-model"
        assert error.feature_types == [AI_PROVIDER_FEATURE_KUMA]
    assert one_queries == five_queries
    assert one_rows == five_rows


@pytest.mark.django_db
def test_get_model_usage_counts_per_consumer_features_only(monkeypatch):
    class CountingFeatureType(AIProviderModelFeatureType):
        type = "counting_feature"

        def count_model_references(
            self, provider_type, model_identifier, workspace=None
        ):
            return 3

    class PlainFeatureType(AIProviderModelFeatureType):
        type = "plain_feature"

    class DefaultModelFeatureType(AIProviderModelFeatureType):
        type = "default_model_feature"
        supports_default_model = True

    monkeypatch.setattr(
        ai_provider_model_feature_type_registry,
        "registry",
        {
            "counting_feature": CountingFeatureType(),
            "plain_feature": PlainFeatureType(),
            "default_model_feature": DefaultModelFeatureType(),
        },
    )
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-4o"
    )

    assert AIProviderHandler.get_model_usage(model) == {
        "counting_feature": 3,
        "plain_feature": 0,
    }


@pytest.mark.django_db
def test_get_model_usage_passes_the_provider_scope(monkeypatch, data_fixture):
    calls = []

    class RecordingFeatureType(AIProviderModelFeatureType):
        type = "recording_feature"

        def count_model_references(
            self, provider_type, model_identifier, workspace=None
        ):
            calls.append((provider_type, model_identifier, workspace))
            return 0

    monkeypatch.setattr(
        ai_provider_model_feature_type_registry,
        "registry",
        {"recording_feature": RecordingFeatureType()},
    )
    workspace = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="secret", workspace=workspace
    )
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-4o"
    )

    assert AIProviderHandler.get_model_usage(model) == {"recording_feature": 0}
    assert calls == [("openai", "gpt-4o", workspace)]


@pytest.mark.django_db
def test_get_model_usage_excludes_selected_default_model_feature_types(monkeypatch):
    class ConsumerFeatureType(AIProviderModelFeatureType):
        type = "consumer_feature"

    class DefaultModelFeatureType(AIProviderModelFeatureType):
        type = "default_model_feature"
        supports_default_model = True

    monkeypatch.setattr(
        ai_provider_model_feature_type_registry,
        "registry",
        {
            "consumer_feature": ConsumerFeatureType(),
            "default_model_feature": DefaultModelFeatureType(),
        },
    )
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="gpt-4o",
        feature_types=["consumer_feature", "default_model_feature"],
    )

    assert AIProviderHandler.get_model_usage(model) == {"consumer_feature": 0}

    AIProviderHandler.update_feature_setting(
        "default_model_feature", AI_PROVIDER_FEATURE_MODE_MODEL, model=model
    )

    assert AIProviderHandler.get_model_usage(model) == {"consumer_feature": 0}
