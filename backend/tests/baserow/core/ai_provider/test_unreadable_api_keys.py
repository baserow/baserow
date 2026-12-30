import pytest

from baserow.contrib.integrations.ai.models import AIIntegration
from baserow.core.ai_provider.handler import AIProviderHandler
from baserow.core.ai_provider.legacy_import import plan_workspace_import
from baserow.core.ai_provider.models import AIProviderConfig, AIProviderModel
from baserow.core.generative_ai.exceptions import GenerativeAIPromptError
from baserow.core.generative_ai.registries import generative_ai_model_type_registry
from baserow.core.models import Workspace
from baserow.test_utils.helpers import unreadable_secret


@pytest.fixture
def openai(settings):
    settings.BASEROW_OPENAI_API_KEY = "environment-key"
    settings.BASEROW_OPENAI_MODELS = ["environment-model"]
    return generative_ai_model_type_registry.get("openai")


def create_provider(**kwargs) -> AIProviderConfig:
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key=unreadable_secret(), **kwargs
    )
    AIProviderModel.objects.create(provider_config=provider, model_identifier="gpt")
    return AIProviderConfig.objects.get(id=provider.id)


@pytest.mark.django_db
def test_a_provider_with_an_unreadable_key_is_listed_but_not_used(openai):
    provider = create_provider()

    assert openai.get_enabled_models() == ["gpt"]
    assert openai.is_enabled()
    with pytest.raises(GenerativeAIPromptError, match="can't be read"):
        openai.prompt("gpt", "Hi")
    [result] = AIProviderHandler.test_models([provider.models.get()])
    assert "can't be read" in result["error"]


@pytest.mark.django_db
def test_unreadable_workspace_settings_dont_fall_back_to_another_key(
    data_fixture, openai
):
    legacy_settings = {"openai": {"api_key": unreadable_secret(), "models": ["gpt"]}}
    workspace = data_fixture.create_workspace(
        generative_ai_models_settings=legacy_settings
    )
    workspace = Workspace.objects.get(id=workspace.id)

    assert openai.get_enabled_models(workspace) == ["gpt"]
    with pytest.raises(GenerativeAIPromptError, match="can't be read"):
        openai.prompt("gpt", "Hi", workspace=workspace)


@pytest.mark.django_db
def test_an_unreadable_integration_key_doesnt_fall_back_to_another_key(
    data_fixture, openai
):
    integration = data_fixture.create_integration(
        AIIntegration, ai_settings={"openai": {"api_key": unreadable_secret()}}
    )
    integration = AIIntegration.objects.get(id=integration.id)

    override = openai.get_atomic_settings_override(integration.ai_settings["openai"])

    with pytest.raises(GenerativeAIPromptError, match="can't be read"):
        openai.prompt("environment-model", "Hi", settings_override=override)


@pytest.mark.django_db
def test_a_provider_with_an_unreadable_key_can_be_edited_and_keeps_it():
    provider = create_provider()
    stored = provider.api_key.stored

    AIProviderHandler.create_model(provider, model_identifier="gpt-2")
    provider = AIProviderHandler.update_provider(
        provider, extra_settings={"organization": "org-1"}
    )
    assert provider.extra_settings == {"organization": "org-1"}
    assert provider.api_key.stored == stored

    assert AIProviderHandler.update_provider(provider, api_key="new").api_key == "new"


@pytest.mark.django_db
def test_an_unreadable_workspace_key_is_not_copied_to_a_provider(data_fixture):
    legacy_settings = {"openai": {"api_key": unreadable_secret(), "models": ["gpt"]}}
    data_fixture.create_workspace(generative_ai_models_settings=legacy_settings)

    plan = plan_workspace_import(AIProviderConfig, AIProviderModel, Workspace)

    assert plan.planned == []
    assert "can't be read" in plan.skipped[0].reason
