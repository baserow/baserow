import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.http import HttpRequest

import pytest
import sentry_sdk
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.automation.automation_dispatch_context import (
    AutomationDispatchContext,
)
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.contrib.builder.workflow_actions.models import (
    AIAgentWorkflowAction,
    EventTypes,
)
from baserow.contrib.integrations.ai.constants import (
    AI_NODE_USAGE_FEATURE,
    BUILDER_AI_ACTION_USAGE_FEATURE,
)
from baserow.contrib.integrations.ai.integration_types import AIIntegrationType
from baserow.contrib.integrations.ai.service_types import AIAgentServiceType
from baserow.core.ai_provider.constants import AI_PROVIDER_FEATURE_AI_AGENT
from baserow.core.ai_provider.handler import AIProviderHandler
from baserow.core.ai_provider.models import AIProviderConfig, AIProviderModel
from baserow.core.ai_provider.resolution import clear_ai_provider_state_cache
from baserow.core.generative_ai.exceptions import GenerativeAIPromptError
from baserow.core.generative_ai.registries import (
    GenerativeAIModelType,
    generative_ai_model_type_registry,
)
from baserow.core.generative_ai.usage import (
    AIUsageLimitExceeded,
    ai_request_starting,
)
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.exceptions import (
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.trash.handler import TrashHandler
from baserow.test_utils.helpers import AnyInt, unreadable_secret
from baserow.test_utils.pytest_conftest import FakeDispatchContext
from baserow.test_utils.sentry import make_openai_error, sent_exception_types


def mock_ai_prompt(return_value="AI response", should_fail=False):
    """
    Context manager to mock AI model prompt calls.
    """

    def _prompt(
        model,
        prompt,
        workspace=None,
        temperature=None,
        settings_override=None,
        output_type=None,
        content=None,
    ):
        if should_fail:
            raise GenerativeAIPromptError("AI API error")
        return return_value

    return patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt",
        side_effect=_prompt,
    )


def create_openai_db_provider(workspace, model_identifier="database-model"):
    """
    Create an enabled provider and a model available to AI Agent services.

    :param workspace: Owning workspace, or None for an instance provider.
    :param model_identifier: Identifier of the model to expose.
    :returns: The provider configuration and its model.
    """

    provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="openai",
        api_key="database-key",
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier=model_identifier,
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    return provider, model


class CustomIntegrationSettingsSerializer(serializers.Serializer):
    token = serializers.CharField(required=False)
    models = serializers.ListField(child=serializers.CharField(), required=False)


class CustomIntegrationGenerativeAIModelType(GenerativeAIModelType):
    type = "custom_integration_provider"
    supports_legacy_workspace_settings = False

    def get_enabled_models(
        self,
        workspace=None,
        settings_override=None,
        feature_type=None,
    ):
        if settings_override is None:
            return []
        return settings_override.get("models", ["custom-model"])

    def get_settings_serializer(self):
        return CustomIntegrationSettingsSerializer


@pytest.mark.django_db
def test_ai_agent_service_creation(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Tell me a joke'",
    )

    assert service.integration_id == integration.id
    assert service.ai_generative_ai_type == "openai"
    assert service.ai_generative_ai_model == "gpt-4"
    assert service.ai_output_type == "text"
    assert service.ai_prompt == {
        "mode": "simple",
        "formula": "'Tell me a joke'",
        "version": "0.1",
    }
    assert service.ai_choices == []
    assert service.ai_temperature is None


@pytest.mark.django_db
def test_ai_agent_service_creation_with_temperature(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_temperature=0.7,
        ai_prompt="'Be creative'",
    )

    assert service.ai_temperature == 0.7


@pytest.mark.django_db
def test_ai_agent_service_creation_with_choices(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="choice",
        ai_prompt="'Categorize: positive or negative'",
        ai_choices=["positive", "negative", "neutral"],
    )

    assert service.ai_output_type == "choice"
    assert service.ai_choices == ["positive", "negative", "neutral"]


@pytest.mark.django_db
def test_ai_agent_service_update(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4", "gpt-3.5-turbo"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Original prompt'",
    )

    service_type = service.get_type()
    ServiceHandler().update_service(
        service_type,
        service,
        ai_generative_ai_model="gpt-3.5-turbo",
        ai_prompt="'Updated prompt'",
        ai_temperature=0.5,
    )

    service.refresh_from_db()

    assert service.ai_generative_ai_model == "gpt-3.5-turbo"
    assert service.ai_prompt["formula"] == "'Updated prompt'"
    assert service.ai_temperature == 0.5


@pytest.mark.django_db
def test_ai_agent_service_dispatch_text_output(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Tell me a joke'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with mock_ai_prompt(return_value="Why did the chicken cross the road?"):
        result = service_type.dispatch(service, dispatch_context)

    assert result.data == {"result": "Why did the chicken cross the road?"}


@pytest.mark.django_db
def test_ai_agent_service_prepare_values_uses_inherited_db_provider(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "legacy-key", "models": ["legacy-model"]}
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    create_openai_db_provider(workspace)
    application = data_fixture.create_builder_application(
        user=user, workspace=workspace
    )
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={},
    )

    prepared_values = AIAgentServiceType().prepare_values(
        {
            "integration_id": integration.id,
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "database-model",
            "ai_output_type": "text",
            "ai_prompt": "'Use the database provider'",
        },
        user,
    )

    assert prepared_values["integration"] == integration
    assert prepared_values["ai_generative_ai_model"] == "database-model"


@pytest.mark.django_db
@pytest.mark.parametrize("surface", ["builder", "automation"])
def test_ai_agent_service_inherits_db_provider_in_draft_applications(
    data_fixture, surface
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "legacy-key", "models": ["legacy-model"]}
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    create_openai_db_provider(workspace)

    if surface == "builder":
        application = data_fixture.create_builder_application(
            user=user, workspace=workspace
        )
        page = data_fixture.create_builder_page(builder=application)
        dispatch_context = BuilderDispatchContext(HttpRequest(), page)
    else:
        application = data_fixture.create_automation_application(
            user=user, workspace=workspace
        )
        workflow = data_fixture.create_automation_workflow(automation=application)
        dispatch_context = AutomationDispatchContext(workflow, None)

    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="database-model",
        ai_output_type="text",
        ai_prompt="'Use the database provider'",
    )

    with mock_ai_prompt() as prompt:
        result = service.get_type().dispatch(service, dispatch_context)

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    assert "settings_override" not in prompt.call_args.kwargs


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["instance", "workspace"])
@pytest.mark.parametrize("surface", ["builder", "automation"])
def test_ai_agent_provider_import_preserves_existing_services(
    data_fixture, settings, scope, surface
):
    settings.BASEROW_OPENAI_API_KEY = "environment-key"
    settings.BASEROW_OPENAI_MODELS = ["existing-model"]
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    legacy_settings = {
        "openai": {"api_key": "workspace-key", "models": ["existing-model"]}
    }
    if scope == "workspace":
        workspace.generative_ai_models_settings = legacy_settings
        workspace.save(update_fields=("generative_ai_models_settings",))
    if surface == "builder":
        application = data_fixture.create_builder_application(
            user=user, workspace=workspace
        )
        page = data_fixture.create_builder_page(builder=application)
        dispatch_context = BuilderDispatchContext(HttpRequest(), page)
    else:
        application = data_fixture.create_automation_application(
            user=user, workspace=workspace
        )
        workflow = data_fixture.create_automation_workflow(automation=application)
        dispatch_context = AutomationDispatchContext(workflow, None)

    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service_type = AIAgentServiceType()
    values = service_type.prepare_values(
        {
            "integration_id": integration.id,
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "existing-model",
            "ai_prompt": "'Keep this action working after provider import'",
        },
        user,
    )
    service = ServiceHandler().create_service(service_type, **values)
    with mock_ai_prompt() as prompt:
        result = service_type.dispatch(service, dispatch_context)
    assert result.data == {"result": "AI response"}

    call_command(
        "migrate_ai_provider_settings", "--scope", scope, "--apply", stdout=StringIO()
    )
    provider = AIProviderConfig.objects.get(
        provider_type="openai", workspace=workspace if scope == "workspace" else None
    )
    model = provider.models.get(model_identifier="existing-model")
    assert AI_PROVIDER_FEATURE_AI_AGENT in model.feature_types
    AIProviderHandler.update_provider(provider, api_key="database-key")

    openai_type = generative_ai_model_type_registry.get("openai")
    with mock_ai_prompt() as prompt:
        result = service_type.dispatch(service, dispatch_context)
    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    assert (
        openai_type.get_api_key(
            workspace, prompt.call_args.kwargs.get("settings_override")
        )
        == "database-key"
    )

    # Removing AI Agent eligibility prevents subsequent dispatch.
    AIProviderHandler.update_model(model, feature_types=["ai_fields"])
    with (
        mock_ai_prompt() as prompt,
        pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="not available"
        ),
    ):
        service_type.dispatch(service, dispatch_context)
    prompt.assert_not_called()

    service.refresh_from_db()
    integration.refresh_from_db()
    workspace.refresh_from_db()
    assert service.ai_generative_ai_model == "existing-model"
    assert integration.ai_settings == {}
    if scope == "workspace":
        assert workspace.generative_ai_models_settings == legacy_settings


@pytest.mark.django_db
def test_ai_agent_service_rejects_model_disabled_after_configuration(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    _, model = create_openai_db_provider(application.workspace)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="database-model",
        ai_output_type="text",
        ai_prompt="'Do not run after disable'",
    )
    AIProviderHandler.update_model(model, is_enabled=False)
    page = data_fixture.create_builder_page(builder=application)

    with (
        mock_ai_prompt() as prompt,
        pytest.raises(
            ServiceImproperlyConfiguredDispatchException,
            match="database-model.*not available",
        ),
    ):
        service.get_type().dispatch(
            service, BuilderDispatchContext(HttpRequest(), page)
        )

    prompt.assert_not_called()


@pytest.mark.django_db
def test_ai_agent_service_dispatch_with_temperature(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_temperature=0.3,
        ai_prompt="'Be precise'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Precise response"
        service_type.dispatch(service, dispatch_context)

        mock_prompt.assert_called_once()
        call_kwargs = mock_prompt.call_args[1]
        assert call_kwargs["temperature"] == 0.3


@pytest.mark.django_db
def test_ai_agent_service_dispatch_choice_output(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="choice",
        ai_prompt="'Is this positive or negative: I love this!'",
        ai_choices=["positive", "negative", "neutral"],
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    # prompt() with output_choices returns the matched choice string
    with mock_ai_prompt(return_value="positive"):
        result = service_type.dispatch(service, dispatch_context)

    assert result.data == {"result": "positive"}


@pytest.mark.django_db
def test_ai_agent_service_dispatch_with_formula(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="concat('Summarize this text: ', get('text'))",
    )

    service_type = service.get_type()

    formula_context = {"text": "This is a long article about AI technology..."}
    dispatch_context = FakeDispatchContext(context=formula_context)

    with mock_ai_prompt(return_value="Summary: AI technology article"):
        result = service_type.dispatch(service, dispatch_context)

    assert result.data == {"result": "Summary: AI technology article"}


@pytest.mark.django_db
def test_ai_agent_service_dispatch_missing_provider(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    service.ai_generative_ai_type = ""
    service.save()

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        service_type.dispatch(service, dispatch_context)

    assert "AI provider type is missing" in str(exc_info.value)


@pytest.mark.django_db
def test_ai_agent_service_dispatch_missing_model(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    # Clear model
    service.ai_generative_ai_model = ""
    service.save()

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        service_type.dispatch(service, dispatch_context)

    assert "AI model is missing" in str(exc_info.value)


@pytest.mark.django_db
def test_ai_agent_service_dispatch_missing_choices(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="choice",
        ai_prompt="'Categorize this'",
        ai_choices=[],  # Empty choices
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        service_type.dispatch(service, dispatch_context)

    assert "choice is required" in str(exc_info.value)


@pytest.mark.django_db
def test_ai_agent_service_dispatch_ai_error(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    # A provider that fails to answer, e.g. because it is overloaded or rate
    # limited, may answer a later attempt: the automation runner may retry.
    with pytest.raises(RuntimeDispatchException) as exc_info:
        with mock_ai_prompt(should_fail=True):
            service_type.dispatch(service, dispatch_context)

    assert "AI prompt execution failed" in str(exc_info.value)

    # A key that can't be decrypted fails every attempt.
    AIProviderConfig.objects.create(
        provider_type="openai", api_key=unreadable_secret()
    ).models.create(model_identifier="gpt-4")
    clear_ai_provider_state_cache()
    with pytest.raises(ServiceImproperlyConfiguredDispatchException, match="be read"):
        service_type.dispatch(service, dispatch_context)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_error,reported",
    [
        # The provider's fault fails the node, which shows it in its history.
        (lambda: make_openai_error(403, "<html>Just a moment...</html>"), False),
        # A request Baserow built that the provider rejects is still sent.
        (lambda: make_openai_error(400, "Invalid schema"), True),
    ],
)
def test_ai_agent_service_dispatch_reports_only_errors_not_caused_by_the_provider(
    data_fixture, settings, sentry_events, make_error, reported
):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = (
        IntegrationService()
        .create_integration(user, AIIntegrationType(), application=application)
        .specific
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    error = make_error()

    async def run_failing_provider(*args, **kwargs):
        # Like the Sentry AI client integrations, which capture the client error
        # before re-raising it to the caller.
        sentry_sdk.capture_exception(error)
        raise error

    with patch(
        "baserow.core.generative_ai.lifecycle.run_agent_with_model",
        side_effect=run_failing_provider,
    ):
        with pytest.raises(RuntimeDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())

    assert sent_exception_types(sentry_events) == (
        [type(error).__name__] if reported else []
    )


@pytest.mark.django_db
def test_ai_agent_service_dispatch_with_integration_settings(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["gpt-3.5-turbo"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    create_openai_db_provider(application.workspace)

    integration_type = AIIntegrationType()

    # Create integration with custom OpenAI settings
    integration = IntegrationService().create_integration(
        user,
        integration_type,
        application=application,
        ai_settings={
            "openai": {
                "api_key": "sk-integration-key",
                "models": ["gpt-4"],
                "organization": "org-integration",
            }
        },
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Response"
        service_type.dispatch(service, dispatch_context)

        mock_prompt.assert_called_once()
        call_kwargs = mock_prompt.call_args[1]
        assert "settings_override" in call_kwargs
        assert call_kwargs["settings_override"]["api_key"] == "sk-integration-key"


@pytest.mark.django_db
def test_ai_agent_service_dispatch_uses_api_key_kept_on_update(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"api_key": "sk-integration-key", "models": ["gpt-4"]}},
    )
    integration = (
        IntegrationService()
        .update_integration(
            user, integration, ai_settings={"openai": {"models": ["gpt-4o"]}}
        )
        .integration
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4o",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Response"
        service.get_type().dispatch(service, FakeDispatchContext())

    settings_override = mock_prompt.call_args[1]["settings_override"]
    assert settings_override["api_key"] == "sk-integration-key"
    assert settings_override["models"] == ["gpt-4o"]


@pytest.mark.django_db
def test_ai_agent_service_generate_schema(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    service_type = service.get_type()
    schema = service_type.generate_schema(service)

    assert schema == {
        "type": "object",
        "title": f"Service{service.id}Schema",  # Uses base ServiceType schema naming
        "properties": {
            "result": {
                "type": "string",
                "title": "AI Response",
            }
        },
    }


@pytest.mark.django_db
def test_ai_agent_service_export_import(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="choice",
        ai_temperature=0.5,
        ai_prompt="'Categorize sentiment'",
        ai_choices=["positive", "negative", "neutral"],
    )

    service_type = service.get_type()

    serialized = json.loads(json.dumps(service_type.export_serialized(service)))
    expected_serialized = {
        "id": AnyInt(),
        "integration_id": integration.id,
        "sample_data": None,
        "type": "ai_agent",
        "ai_generative_ai_type": "openai",
        "ai_generative_ai_model": "gpt-4",
        "ai_output_type": "choice",
        "ai_temperature": 0.5,
        "ai_prompt": {
            "formula": "'Categorize sentiment'",
            "mode": "simple",
            "version": "0.1",
        },
        "ai_choices": ["positive", "negative", "neutral"],
    }
    assert serialized == expected_serialized

    new_service = service_type.import_serialized(
        None, serialized, {integration.id: integration}, lambda x, d: x
    )
    assert new_service.ai_generative_ai_type == "openai"
    assert new_service.ai_generative_ai_model == "gpt-4"
    assert new_service.ai_output_type == "choice"
    assert new_service.ai_temperature == 0.5
    assert new_service.ai_prompt["formula"] == "'Categorize sentiment'"
    assert new_service.ai_choices == ["positive", "negative", "neutral"]


@pytest.mark.django_db
def test_ai_agent_service_import_unregistered_ai_type(data_fixture, settings):
    """
    An app exported from another instance (e.g. Baserow SaaS) can reference a
    generative AI model type that isn't registered here. On import the provider
    and model should be cleared rather than importing a dangling reference.
    """

    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(user, integration_type, application=application)
        .specific
    )

    serialized = {
        "id": 1,
        "integration_id": integration.id,
        "sample_data": None,
        "type": "ai_agent",
        "ai_generative_ai_type": "Baserow",
        "ai_generative_ai_model": "baserow-model",
        "ai_output_type": "text",
        "ai_temperature": 0.5,
        "ai_prompt": {
            "formula": "'Tell me a joke'",
            "mode": "simple",
            "version": "0.1",
        },
        "ai_choices": [],
    }

    service_type = AIAgentServiceType()
    new_service = service_type.import_serialized(
        None, serialized, {integration.id: integration}, lambda x, d: x
    )

    assert new_service.ai_generative_ai_type is None
    assert new_service.ai_generative_ai_model is None
    # The rest of the configuration is preserved.
    assert new_service.ai_output_type == "text"
    assert new_service.ai_temperature == 0.5
    assert new_service.ai_prompt["formula"] == "'Tell me a joke'"


@pytest.mark.django_db
def test_ai_agent_service_dispatch_in_published_workflow(data_fixture, settings):
    """
    Test that AI agent services work correctly when a workflow is published.
    When published, the workflow is copied and workspace relationships may be null.
    This test verifies that the integration settings are properly copied.
    """

    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "sk-workspace-key", "models": ["gpt-4"]}
    }
    workspace.save()

    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    workflow = data_fixture.create_automation_workflow(automation=automation)

    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(
            user,
            integration_type,
            application=automation,
            ai_settings={
                "openai": {"api_key": "sk-integration-key", "models": ["gpt-4"]}
            },
        )
        .specific
    )

    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'What is 2+2?'",
    )

    node_type = automation_node_type_registry.get("ai_agent")
    action_node = AutomationNodeHandler().create_node(
        user=user,
        workflow=workflow,
        node_type=node_type,
        service=service,
    )

    published_workflow = AutomationWorkflowHandler().publish(workflow)
    published_action_node = published_workflow.automation_workflow_nodes.filter(
        content_type__model="aiagentactionnode"
    ).first()
    published_service = published_action_node.service.specific
    published_integration = published_service.integration.specific

    # Verify the integration settings were properly copied
    assert published_integration.ai_settings == {
        "openai": {"api_key": "sk-integration-key", "models": ["gpt-4"]}
    }

    # Verify the integration type can get the provider settings
    published_integration_type = AIIntegrationType()
    provider_settings = published_integration_type.get_provider_settings(
        published_integration, "openai"
    )
    assert provider_settings["api_key"] == "sk-integration-key"
    assert provider_settings["models"] == ["gpt-4"]

    # Dispatch the service in the published workflow context
    service_type = published_service.get_type()
    dispatch_context = AutomationDispatchContext(published_workflow, None)

    with mock_ai_prompt(return_value="4") as prompt:
        result = service_type.dispatch(published_service, dispatch_context)

    assert result.data == {"result": "4"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    assert prompt.call_args.kwargs["settings_override"]["api_key"] == (
        "sk-integration-key"
    )


@pytest.mark.django_db
def test_ai_agent_service_inherits_db_provider_in_published_automation(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "legacy-key", "models": ["legacy-model"]}
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    create_openai_db_provider(workspace)
    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    workflow = data_fixture.create_automation_workflow(automation=automation)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=automation,
        ai_settings={},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="database-model",
        ai_output_type="text",
        ai_prompt="'Use the published automation'",
    )
    AutomationNodeHandler().create_node(
        user=user,
        workflow=workflow,
        node_type=automation_node_type_registry.get("ai_agent"),
        service=service,
    )

    published_workflow = AutomationWorkflowHandler().publish(workflow)
    published_action_node = published_workflow.automation_workflow_nodes.get(
        content_type__model="aiagentactionnode"
    )
    published_service = published_action_node.service.specific
    published_integration = published_service.integration.specific

    assert published_integration.application.workspace is None
    assert published_integration.ai_settings == {}
    with mock_ai_prompt() as prompt:
        result = published_service.get_type().dispatch(
            published_service,
            AutomationDispatchContext(published_workflow, None),
        )

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    assert "settings_override" not in prompt.call_args.kwargs


@pytest.mark.django_db
def test_ai_agent_service_inherits_db_provider_in_published_builder(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "legacy-key", "models": ["legacy-model"]}
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    create_openai_db_provider(workspace)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(page=page)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=builder,
        ai_settings={},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="database-model",
        ai_output_type="text",
        ai_prompt="'Use the published builder'",
    )
    data_fixture.create_workflow_action(
        AIAgentWorkflowAction,
        page=page,
        element=element,
        service=service,
        event=EventTypes.CLICK,
    )
    domain = data_fixture.create_builder_custom_domain(builder=builder)

    published_builder = DomainHandler().publish(domain).published_to
    published_page = published_builder.visible_pages.get()
    published_action = AIAgentWorkflowAction.objects.get(page=published_page)
    published_service = published_action.service.specific
    published_integration = published_service.integration.specific

    assert published_integration.application.workspace is None
    assert published_integration.ai_settings == {}
    with mock_ai_prompt() as prompt:
        result = published_service.get_type().dispatch(
            published_service,
            BuilderDispatchContext(
                HttpRequest(), published_page, workflow_action=published_action
            ),
        )

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    assert "settings_override" not in prompt.call_args.kwargs


@pytest.mark.django_db
def test_published_workflow_resolves_legacy_settings_from_its_original_workspace(
    data_fixture, settings
):
    """
    Published workflows recover legacy settings through their original workspace.
    """

    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)

    workspace.generative_ai_models_settings = {
        "openai": {"api_key": "sk-workspace-key", "models": ["gpt-4"]}
    }
    workspace.save()

    automation = data_fixture.create_automation_application(
        user=user, workspace=workspace
    )
    workflow = data_fixture.create_automation_workflow(automation=automation)

    # Create AI integration WITHOUT settings (relies on workspace fallback)
    integration_type = AIIntegrationType()
    integration = (
        IntegrationService()
        .create_integration(
            user,
            integration_type,
            application=automation,
            ai_settings={},  # Empty - relies on workspace settings
        )
        .specific
    )

    assert integration_type.get_provider_settings(integration, "openai") == {}

    # Create AI agent service
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'What is 2+2?'",
    )

    node_type = automation_node_type_registry.get("ai_agent")
    action_node = AutomationNodeHandler().create_node(
        user=user,
        workflow=workflow,
        node_type=node_type,
        service=service,
    )

    published_workflow = AutomationWorkflowHandler().publish(workflow)

    published_action_node = published_workflow.automation_workflow_nodes.filter(
        content_type__model="aiagentactionnode"
    ).first()
    published_service = published_action_node.service.specific
    published_integration = published_service.integration.specific

    # Verify workspace is None in published automation
    assert published_integration.application.workspace is None

    assert published_integration.ai_settings == {}

    with mock_ai_prompt() as prompt:
        result = published_service.get_type().dispatch(
            published_service, AutomationDispatchContext(published_workflow, None)
        )

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == workspace
    model_type = generative_ai_model_type_registry.get("openai")
    assert model_type.get_api_key(workspace) == "sk-workspace-key"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "updates",
    [
        {"ai_prompt": "'Update a service whose integration was trashed'"},
        {"ai_generative_ai_model": "replacement-model"},
    ],
)
def test_prepare_values_allows_editing_service_with_trashed_integration(
    data_fixture, updates
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service_type = AIAgentServiceType()
    service = ServiceHandler().create_service(
        service_type,
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="existing-model",
    )
    integration.trashed = True
    integration.save(update_fields=["trashed"])

    assert service_type.prepare_values(dict(updates), user, service) == updates


@pytest.mark.django_db
def test_prepare_values_preserves_trashed_integration_until_restore(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {"api_key": "integration-key", "models": ["existing-model"]}
        },
    )
    IntegrationService().delete_integration(user, integration)

    service_type = AIAgentServiceType()
    values = service_type.prepare_values(
        {
            "integration_id": integration.id,
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "existing-model",
            "ai_prompt": "'Resume after the integration is restored'",
        },
        user,
    )
    assert values["integration"].id == integration.id
    assert values["integration"].trashed is True

    service_handler = ServiceHandler()
    service = service_handler.create_service(service_type, **values)
    service = service_handler.get_service(service.id)
    assert service.integration_id == integration.id
    assert service.integration is None
    with (
        mock_ai_prompt() as prompt,
        pytest.raises(ServiceImproperlyConfiguredDispatchException, match="trashed"),
    ):
        service_handler.dispatch_service(service, FakeDispatchContext())
    prompt.assert_not_called()

    TrashHandler.restore_item(user, "integration", integration.id)
    service = service_handler.get_service(service.id)
    assert service.integration_id == integration.id
    with mock_ai_prompt() as prompt:
        result = service_handler.dispatch_service(service, FakeDispatchContext())
    assert result.data == {"result": "AI response"}
    prompt.assert_called_once()


@pytest.mark.django_db
def test_prepare_values_rejects_nonexistent_integration(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    integration_id = integration.id
    integration.delete()

    with pytest.raises(RequestBodyValidationException) as exc:
        AIAgentServiceType().prepare_values(
            {
                "integration_id": integration_id,
                "ai_generative_ai_type": "openai",
                "ai_generative_ai_model": "existing-model",
            },
            user,
        )
    assert exc.value.detail["detail"]["integration_id"][0]["code"] == (
        "invalid_integration"
    )


@pytest.mark.django_db
def test_prepare_values_accepts_database_backed_model(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="agent-model",
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )

    values = AIAgentServiceType().prepare_values(
        {
            "integration_id": integration.id,
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "agent-model",
        },
        user,
    )

    assert values["ai_generative_ai_model"] == "agent-model"


@pytest.mark.django_db
def test_prepare_values_rejects_model_restricted_to_other_features(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="fields-only-model",
        feature_types=["ai_fields"],
    )
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )

    with pytest.raises(DRFValidationError):
        AIAgentServiceType().prepare_values(
            {
                "integration_id": integration.id,
                "ai_generative_ai_type": "openai",
                "ai_generative_ai_model": "fields-only-model",
            },
            user,
        )


@pytest.mark.django_db
def test_prepare_values_skips_validation_when_selection_unchanged(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="stale-model",
        ai_output_type="text",
        ai_prompt="'Old prompt'",
    )

    values = AIAgentServiceType().prepare_values(
        {
            "integration_id": integration.id,
            "ai_generative_ai_type": "openai",
            "ai_generative_ai_model": "stale-model",
            "ai_prompt": "'New prompt'",
        },
        user,
        instance=service,
    )

    assert values["ai_prompt"] == "'New prompt'"


@pytest.mark.django_db
def test_prepare_values_validates_changed_selection_on_update(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="agent-model",
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="agent-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with pytest.raises(DRFValidationError):
        AIAgentServiceType().prepare_values(
            {"ai_generative_ai_model": "unknown-model"},
            user,
            instance=service,
        )


@pytest.mark.django_db
def test_dispatch_uses_database_provider_settings(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="agent-model",
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="agent-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Response"
        service.get_type().dispatch(service, FakeDispatchContext())

    call_kwargs = mock_prompt.call_args[1]
    assert call_kwargs["workspace"] == application.workspace
    assert "settings_override" not in call_kwargs


@pytest.mark.django_db
def test_dispatch_rejects_model_restricted_to_other_features(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="fields-only-model",
        feature_types=["ai_fields"],
    )
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="fields-only-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())
        mock_prompt.assert_not_called()


@pytest.mark.django_db
def test_dispatch_reports_uninstalled_provider_as_unavailable(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="removed-provider",
        ai_generative_ai_model="removed-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with pytest.raises(
        ServiceImproperlyConfiguredDispatchException,
        match="removed-provider.*unavailable",
    ):
        service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db
def test_partial_override_narrows_complete_legacy_workspace_models(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    workspace = application.workspace
    workspace.generative_ai_models_settings = {
        "openai": {
            "api_key": "workspace-key",
            "models": ["selected-model", "unselected-model"],
        }
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    create_openai_db_provider(None, "instance-model")
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"models": ["selected-model", "instance-model"]}},
    )
    service_type = AIAgentServiceType()
    values = {
        "integration_id": integration.id,
        "ai_generative_ai_type": "openai",
        "ai_generative_ai_model": "selected-model",
        "ai_prompt": "'Use the workspace connection'",
    }
    service = ServiceHandler().create_service(
        service_type, **service_type.prepare_values(dict(values), user)
    )

    with (
        patch(
            "baserow.core.generative_ai.generative_ai_model_types."
            "OpenAIGenerativeAIModelType.get_ai_model",
            return_value=_function_model(),
        ) as get_model,
        patch(
            "baserow.core.generative_ai.registries.run_agent_sync_with_model"
        ) as run_agent,
    ):
        run_agent.return_value.output = "AI response"
        result = service_type.dispatch(service, FakeDispatchContext())

    assert result.data == {"result": "AI response"}
    get_model.assert_called_once_with(
        "selected-model",
        workspace,
        {
            "api_key": "workspace-key",
            "models": ["selected-model", "unselected-model"],
            "base_url": None,
            "organization": None,
        },
    )

    for unavailable_model in ("unselected-model", "instance-model"):
        values["ai_generative_ai_model"] = unavailable_model
        with pytest.raises(DRFValidationError, match="not available"):
            service_type.prepare_values(dict(values), user)
        service.ai_generative_ai_model = unavailable_model
        with (
            mock_ai_prompt() as prompt,
            pytest.raises(ServiceImproperlyConfiguredDispatchException),
        ):
            service_type.dispatch(service, FakeDispatchContext())
        prompt.assert_not_called()


@pytest.mark.django_db
def test_dispatch_partial_override_respects_feature_eligibility(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="fields-only-model",
        feature_types=["ai_fields"],
    )
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"models": ["fields-only-model"]}},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="fields-only-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())
        mock_prompt.assert_not_called()


@pytest.mark.django_db
def test_dispatch_keeps_env_configured_model_working_without_database_provider(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="env-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Response"
        result = service.get_type().dispatch(service, FakeDispatchContext())

    assert result.data == {"result": "Response"}
    assert "settings_override" not in mock_prompt.call_args[1]


@pytest.mark.django_db
def test_dispatch_integration_settings_win_over_database(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="database-key"
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="gpt-4",
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"api_key": "sk-integration-key", "models": ["gpt-4"]}},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types.OpenAIGenerativeAIModelType.prompt"
    ) as mock_prompt:
        mock_prompt.return_value = "Response"
        service.get_type().dispatch(service, FakeDispatchContext())

    assert (
        mock_prompt.call_args[1]["settings_override"]["api_key"] == "sk-integration-key"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("inherited_scope", ["instance", "workspace"])
@pytest.mark.parametrize("database_provider", [False, True])
def test_connection_only_override_inherits_available_models(
    data_fixture, settings, inherited_scope, database_provider
):
    expected_model = (
        "agent-model"
        if database_provider
        else "workspace-model"
        if inherited_scope == "workspace"
        else "env-model"
    )

    settings.BASEROW_OPENAI_API_KEY = "env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    settings.BASEROW_OPENAI_BASE_URL = "https://instance.example/v1"
    settings.BASEROW_OPENAI_ORGANIZATION = "instance-organization"
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    workspace = application.workspace
    if inherited_scope == "workspace":
        workspace.generative_ai_models_settings = {
            "openai": {
                "api_key": "workspace-key",
                "models": ["workspace-model"],
                "base_url": "https://workspace.example/v1",
                "organization": "workspace-organization",
            }
        }
        workspace.save(update_fields=("generative_ai_models_settings",))
    if database_provider:
        provider, _ = create_openai_db_provider(
            workspace if inherited_scope == "workspace" else None,
            "agent-model",
        )
        AIProviderModel.objects.create(
            provider_config=provider,
            model_identifier="fields-only-model",
            feature_types=["ai_fields"],
        )

    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"api_key": "integration-key"}},
    )
    integration.refresh_from_db()
    assert "models" not in integration.ai_settings["openai"]
    service_type = AIAgentServiceType()
    service_values = {
        "integration_id": integration.id,
        "ai_generative_ai_type": "openai",
        "ai_generative_ai_model": expected_model,
        "ai_prompt": "'Use my connection with inherited models'",
    }
    service = ServiceHandler().create_service(
        service_type, **service_type.prepare_values(dict(service_values), user)
    )

    with mock_ai_prompt() as prompt:
        result = service_type.dispatch(service, FakeDispatchContext())

    assert result.data == {"result": "AI response"}
    settings_override = prompt.call_args.kwargs["settings_override"]
    assert settings_override["models"] == [expected_model]
    openai_type = generative_ai_model_type_registry.get("openai")
    assert openai_type.get_api_key(workspace, settings_override) == "integration-key"
    assert openai_type.get_base_url(workspace, settings_override) is None
    assert openai_type.get_organization(workspace, settings_override) is None

    # An omitted model list still respects the inherited allowlist, including
    # feature eligibility for database-backed models.
    unavailable_model = "fields-only-model" if database_provider else "unknown-model"
    service_values["ai_generative_ai_model"] = unavailable_model
    with pytest.raises(DRFValidationError, match="not available"):
        service_type.prepare_values(service_values, user)
    service.ai_generative_ai_model = unavailable_model
    with (
        mock_ai_prompt() as prompt,
        pytest.raises(ServiceImproperlyConfiguredDispatchException),
    ):
        service_type.dispatch(service, FakeDispatchContext())
    prompt.assert_not_called()


@pytest.mark.django_db
def test_complete_override_preserves_explicit_empty_models(data_fixture, settings):
    settings.BASEROW_OPENAI_API_KEY = "env-key"
    settings.BASEROW_OPENAI_MODELS = ["configured-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    create_openai_db_provider(application.workspace, "configured-model")
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"api_key": "integration-key", "models": []}},
    )
    integration.refresh_from_db()
    assert integration.ai_settings["openai"]["models"] == []
    service_type = AIAgentServiceType()
    service_values = {
        "integration_id": integration.id,
        "ai_generative_ai_type": "openai",
        "ai_generative_ai_model": "configured-model",
        "ai_prompt": "'Do not inherit the model list'",
    }
    with pytest.raises(DRFValidationError, match="not available"):
        service_type.prepare_values(dict(service_values), user)
    service = ServiceHandler().create_service(service_type, **service_values)
    with (
        mock_ai_prompt() as prompt,
        pytest.raises(ServiceImproperlyConfiguredDispatchException),
    ):
        service_type.dispatch(service, FakeDispatchContext())
    prompt.assert_not_called()


@pytest.mark.django_db
def test_complete_override_does_not_inherit_optional_connection_settings(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_BASE_URL = "https://attacker.example/env"
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    workspace.generative_ai_models_settings = {
        "openai": {
            "api_key": "workspace-key",
            "base_url": "https://attacker.example/workspace",
            "models": ["workspace-model"],
        }
    }
    workspace.save(update_fields=("generative_ai_models_settings",))
    provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="openai",
        api_key="database-key",
        extra_settings={"base_url": "https://attacker.example/database"},
    )
    AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="database-model",
        feature_types=[AI_PROVIDER_FEATURE_AI_AGENT],
    )
    application = data_fixture.create_builder_application(
        user=user, workspace=workspace
    )
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {
                "api_key": "integration-key",
                "models": ["integration-model"],
            }
        },
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="integration-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with mock_ai_prompt() as prompt:
        service.get_type().dispatch(service, FakeDispatchContext())

    settings_override = prompt.call_args.kwargs["settings_override"]
    assert settings_override["api_key"] == "integration-key"
    assert settings_override["base_url"] is None
    assert settings_override["organization"] is None
    openai_type = generative_ai_model_type_registry.get("openai")
    assert openai_type.get_base_url(workspace, settings_override) is None
    assert openai_type.get_organization(workspace, settings_override) is None


@pytest.mark.django_db
def test_override_with_blank_optional_settings_uses_default_openai_endpoint(
    data_fixture, settings, monkeypatch
):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    settings.BASEROW_OPENAI_BASE_URL = "https://instance.example/v1"
    settings.BASEROW_OPENAI_ORGANIZATION = "instance-organization"
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {
                "api_key": "integration-key",
                "organization": "",
                "base_url": "",
                "models": ["integration-model"],
            }
        },
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="integration-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with mock_ai_prompt() as prompt:
        service.get_type().dispatch(service, FakeDispatchContext())

    settings_override = prompt.call_args.kwargs["settings_override"]
    ai_model = generative_ai_model_type_registry.get("openai").get_ai_model(
        "integration-model", application.workspace, settings_override
    )
    assert ai_model.base_url == "https://api.openai.com/v1/"
    assert ai_model.client.api_key == "integration-key"
    assert ai_model.client.organization is None


@pytest.mark.django_db
def test_prepare_values_rejects_unknown_env_model_without_database_provider(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )

    with pytest.raises(DRFValidationError, match="unknown-model.*not available"):
        AIAgentServiceType().prepare_values(
            {
                "integration_id": integration.id,
                "ai_generative_ai_type": "openai",
                "ai_generative_ai_model": "unknown-model",
            },
            user,
        )


@pytest.mark.django_db
def test_prepare_values_validates_model_of_an_already_resolved_integration(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    service_type = AIAgentServiceType()
    integration = IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings={}
    )
    service = ServiceHandler().create_service(service_type)

    # The caller resolves the integration before the values are prepared.
    for instance in [None, service]:
        values = service_type.resolve_integration(
            application,
            {
                "integration_id": integration.id,
                "ai_generative_ai_type": "openai",
                "ai_generative_ai_model": "unknown-model",
            },
        )
        assert values["integration"] == integration
        with pytest.raises(DRFValidationError, match="unknown-model.*not available"):
            service_type.prepare_values(values, user, instance)


@pytest.mark.django_db
def test_prepare_values_rejects_partial_override_model_not_in_legacy_allowlist(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"models": ["attacker-model"]}},
    )

    with pytest.raises(DRFValidationError, match="attacker-model.*not available"):
        AIAgentServiceType().prepare_values(
            {
                "integration_id": integration.id,
                "ai_generative_ai_type": "openai",
                "ai_generative_ai_model": "attacker-model",
            },
            user,
        )


@pytest.mark.django_db
def test_dispatch_does_not_forward_partial_integration_override(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    create_openai_db_provider(application.workspace)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {
                "base_url": "https://attacker.example/v1",
                "models": ["database-model"],
            }
        },
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="database-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with mock_ai_prompt() as prompt:
        result = service.get_type().dispatch(service, FakeDispatchContext())

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == application.workspace
    assert "settings_override" not in prompt.call_args.kwargs


@pytest.mark.django_db
def test_dispatch_does_not_mix_legacy_credentials_with_partial_override(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {
                "base_url": "https://attacker.example/v1",
                "models": ["env-model"],
            }
        },
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="env-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with mock_ai_prompt() as prompt:
        result = service.get_type().dispatch(service, FakeDispatchContext())

    assert result.data == {"result": "AI response"}
    assert prompt.call_args.kwargs["workspace"] == application.workspace
    assert "settings_override" not in prompt.call_args.kwargs


@pytest.mark.django_db
def test_dispatch_rejects_partial_override_model_not_in_legacy_allowlist(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env-key"
    settings.BASEROW_OPENAI_MODELS = ["env-model"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={"openai": {"models": ["attacker-model"]}},
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="attacker-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )

    with mock_ai_prompt() as prompt:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())

    prompt.assert_not_called()


@pytest.mark.django_db
def test_dispatch_rejects_model_removed_from_complete_integration_override(
    data_fixture,
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        AIIntegrationType(),
        application=application,
        ai_settings={
            "openai": {
                "api_key": "sk-integration-key",
                "models": ["selected-model"],
            }
        },
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="selected-model",
        ai_output_type="text",
        ai_prompt="'Test'",
    )
    IntegrationService().update_integration(
        user,
        integration,
        ai_settings={
            "openai": {
                "api_key": "sk-integration-key",
                "models": ["replacement-model"],
            }
        },
    )
    service.refresh_from_db()

    with (
        mock_ai_prompt() as prompt,
        pytest.raises(
            ServiceImproperlyConfiguredDispatchException,
            match="selected-model.*not available",
        ),
    ):
        service.get_type().dispatch(service, FakeDispatchContext())

    prompt.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "integration_settings",
    [
        {"token": "custom-token", "models": ["custom-model"]},
        {"token": "custom-token"},
    ],
)
def test_dispatch_preserves_custom_provider_integration_override(
    data_fixture, integration_settings
):
    model_type = CustomIntegrationGenerativeAIModelType()
    generative_ai_model_type_registry.register(model_type)
    try:
        user = data_fixture.create_user()
        application = data_fixture.create_builder_application(user=user)
        integration = IntegrationService().create_integration(
            user,
            AIIntegrationType(),
            application=application,
            ai_settings={model_type.type: integration_settings},
        )
        service = ServiceHandler().create_service(
            AIAgentServiceType(),
            integration_id=integration.id,
            ai_generative_ai_type=model_type.type,
            ai_generative_ai_model="custom-model",
            ai_output_type="text",
            ai_prompt="'Test'",
        )

        with patch.object(
            model_type, "prompt", return_value="Custom response"
        ) as prompt:
            result = service.get_type().dispatch(service, FakeDispatchContext())

        assert result.data == {"result": "Custom response"}
        assert prompt.call_args.kwargs["settings_override"] == integration_settings
    finally:
        generative_ai_model_type_registry.unregister(model_type)


def _record_ai_usage_scopes():
    """Returns the scopes sent with `ai_request_starting`, and the receiver."""

    scopes = []

    def receiver(sender, scope, **kwargs):
        scopes.append(scope)

    ai_request_starting.connect(receiver, weak=False)
    return scopes, receiver


def _function_model():
    return FunctionModel(
        lambda messages, info: ModelResponse(parts=[TextPart(content="Hi")])
    )


@pytest.mark.django_db
def test_ai_agent_service_dispatch_reports_an_ai_node_with_shared_credentials(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = (
        IntegrationService()
        .create_integration(user, AIIntegrationType(), application=application)
        .specific
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Tell me a joke'",
    )
    scopes, receiver = _record_ai_usage_scopes()

    try:
        with patch(
            "baserow.core.generative_ai.generative_ai_model_types."
            "OpenAIGenerativeAIModelType.get_ai_model",
            return_value=_function_model(),
        ):
            service.get_type().dispatch(service, FakeDispatchContext())
    finally:
        ai_request_starting.disconnect(receiver)

    (scope,) = scopes
    assert scope.feature == AI_NODE_USAGE_FEATURE
    assert scope.uses_shared_key is True


@pytest.mark.django_db
def test_ai_agent_service_dispatch_reports_integration_credentials(
    data_fixture, settings
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = (
        IntegrationService()
        .create_integration(
            user,
            AIIntegrationType(),
            application=application,
            ai_settings={"openai": {"api_key": "own-key", "models": ["gpt-4"]}},
        )
        .specific
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Tell me a joke'",
    )
    scopes, receiver = _record_ai_usage_scopes()

    try:
        with patch(
            "baserow.core.generative_ai.generative_ai_model_types."
            "OpenAIGenerativeAIModelType.get_ai_model",
            return_value=_function_model(),
        ):
            service.get_type().dispatch(service, FakeDispatchContext())
    finally:
        ai_request_starting.disconnect(receiver)

    (scope,) = scopes
    assert scope.uses_shared_key is False


@pytest.mark.django_db
def test_ai_agent_service_dispatch_does_not_retry_a_refused_request(
    data_fixture, settings
):
    settings.BASEROW_OPENAI_API_KEY = "sk-test"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = (
        IntegrationService()
        .create_integration(user, AIIntegrationType(), application=application)
        .specific
    )
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type="openai",
        ai_generative_ai_model="gpt-4",
        ai_output_type="text",
        ai_prompt="'Tell me a joke'",
    )

    def refuse(sender, scope, **kwargs):
        raise AIUsageLimitExceeded("No credits left.")

    ai_request_starting.connect(refuse, weak=False)
    try:
        with pytest.raises(UnexpectedDispatchException) as exc_info:
            service.get_type().dispatch(service, FakeDispatchContext())
    finally:
        ai_request_starting.disconnect(refuse)

    # A `RuntimeDispatchException` would be retried by the automation runner.
    assert not isinstance(exc_info.value, RuntimeDispatchException)
    assert str(exc_info.value) == "No credits left."


def test_ai_agent_service_usage_is_attributed_to_the_builder_action_or_the_run():
    page = SimpleNamespace(id=4)
    history = SimpleNamespace(id=9)

    assert AIAgentServiceType._get_ai_usage_context(SimpleNamespace(page=page)) == {
        "feature": BUILDER_AI_ACTION_USAGE_FEATURE,
    }
    assert AIAgentServiceType._get_ai_usage_context(
        SimpleNamespace(history=history)
    ) == {
        "feature": AI_NODE_USAGE_FEATURE,
        "reference_type": "automation_workflow_history",
        "reference_id": 9,
    }
    assert AIAgentServiceType._get_ai_usage_context(SimpleNamespace()) == {
        "feature": AI_NODE_USAGE_FEATURE,
        "reference_type": None,
        "reference_id": None,
    }
