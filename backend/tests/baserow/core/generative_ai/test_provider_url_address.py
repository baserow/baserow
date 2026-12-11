import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from django.shortcuts import reverse

import pytest
from pydantic_ai.models.openai import OpenAIChatModel
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_400_BAD_REQUEST,
)

from baserow.contrib.integrations.ai.integration_types import AIIntegrationType
from baserow.contrib.integrations.ai.service_types import AIAgentServiceType
from baserow.core.ai_provider.constants import (
    AI_PROVIDER_FEATURE_AI_AGENT,
    AI_PROVIDER_FEATURE_AI_FIELDS,
    AI_PROVIDER_TEST_STATUS_FAILURE,
    AI_PROVIDER_TEST_STATUS_SUCCESS,
)
from baserow.core.ai_provider.models import AIProviderConfig, AIProviderModel
from baserow.core.generative_ai.http import (
    UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE,
    UNSAFE_AI_PROVIDER_URL_MESSAGE,
    UnsafeAIProviderAddress,
    create_address_validating_async_client,
    create_address_validating_client,
)
from baserow.core.generative_ai.openai_compatible import (
    AddressValidatingOllamaProvider,
)
from baserow.core.generative_ai.registries import generative_ai_model_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.exceptions import RuntimeDispatchException
from baserow.core.services.handler import ServiceHandler
from baserow.core.utils import get_all_ips
from baserow.test_utils.pytest_conftest import FakeDispatchContext
from baserow_premium.fields.ai_file import AIFile

PUBLIC_HOSTNAME = "ai.example.com"
PUBLIC_IP = "93.184.216.34"


class _AIProviderRequestHandler(BaseHTTPRequestHandler):
    """Answers like an OpenAI compatible API and records what it's asked."""

    def _answer(self, body):
        self.server.received.append((self.command, self.path))
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/chat/completions"):
            self._answer(
                {
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "llama3",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "pong"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1,
                        "completion_tokens": 1,
                        "total_tokens": 2,
                    },
                }
            )
        else:
            self._answer(
                {
                    "id": "resp_1",
                    "object": "response",
                    "created_at": 1,
                    "model": "gpt-4o",
                    "status": "completed",
                    "output": [
                        {
                            "id": "msg_1",
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": "pong",
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                    "parallel_tool_calls": True,
                    "tool_choice": "auto",
                    "tools": [],
                    "usage": {
                        "input_tokens": 1,
                        "output_tokens": 1,
                        "total_tokens": 2,
                        "input_tokens_details": {"cached_tokens": 0},
                        "output_tokens_details": {"reasoning_tokens": 0},
                    },
                }
            )

    def do_DELETE(self):
        self._answer({"id": "file-1", "object": "file", "deleted": True})

    def log_message(self, *args):
        pass


@pytest.fixture
def ai_provider_server():
    """An OpenAI compatible API listening on a loopback address."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), _AIProviderRequestHandler)
    server.received = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield SimpleNamespace(
        url=f"http://127.0.0.1:{port}", port=port, received=server.received
    )
    server.shutdown()
    server.server_close()
    thread.join()


def _get_all_ips(hostname):
    return [PUBLIC_IP] if hostname == PUBLIC_HOSTNAME else get_all_ips(hostname)


@pytest.fixture
def resolve_to_public_address():
    """Makes `PUBLIC_HOSTNAME` resolve to a public address when a URL is saved."""

    with (
        patch("baserow.core.utils.get_all_ips", side_effect=_get_all_ips),
        patch("baserow.core.generative_ai.http.get_all_ips", side_effect=_get_all_ips),
    ):
        yield


def _ollama_settings(host):
    return {"ollama": {"host": host, "models": ["llama3"]}}


def _openai_settings(base_url):
    return {
        "openai": {"api_key": "sk-test", "models": ["gpt-4o"], "base_url": base_url}
    }


def _create_integration(user, application, ai_settings):
    return IntegrationService().create_integration(
        user, AIIntegrationType(), application=application, ai_settings=ai_settings
    )


def _dispatch(integration, provider_type, model):
    service = ServiceHandler().create_service(
        AIAgentServiceType(),
        integration_id=integration.id,
        ai_generative_ai_type=provider_type,
        ai_generative_ai_model=model,
        ai_output_type="text",
        ai_prompt="'ping'",
    )
    return service.get_type().dispatch(service, FakeDispatchContext())


def _create_provider(workspace, provider_type, extra_settings, model_identifier):
    provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type=provider_type,
        api_key="sk-test" if provider_type == "openai" else "",
        extra_settings=extra_settings,
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier=model_identifier,
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS, AI_PROVIDER_FEATURE_AI_AGENT],
    )
    return provider, model


def _post_integration(api_client, token, application, ai_settings):
    return api_client.post(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        {"type": "ai", "name": "AI", "ai_settings": ai_settings},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://10.0.0.5:11434",
        "http://192.168.1.10",
        "http://169.254.169.254",
        "http://[::1]:11434",
        "http://0.0.0.0:11434",
    ],
)
@pytest.mark.parametrize("build_settings", [_ollama_settings, _openai_settings])
def test_ai_integration_cannot_be_saved_with_non_public_provider_url(
    api_client, data_fixture, url, build_settings
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = _post_integration(api_client, token, application, build_settings(url))

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert UNSAFE_AI_PROVIDER_URL_MESSAGE in json.dumps(response.json()["detail"])


@pytest.mark.django_db
@pytest.mark.parametrize("build_settings", [_ollama_settings, _openai_settings])
def test_ai_integration_cannot_be_updated_with_non_public_provider_url(
    api_client, data_fixture, resolve_to_public_address, build_settings
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(
        user, application, build_settings("https://ai.example.com")
    )

    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        {"ai_settings": build_settings("http://127.0.0.1:11434")},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert UNSAFE_AI_PROVIDER_URL_MESSAGE in json.dumps(response.json()["detail"])


@pytest.mark.django_db
@pytest.mark.parametrize("build_settings", [_ollama_settings, _openai_settings])
def test_ai_integration_can_be_saved_with_public_provider_url(
    api_client, data_fixture, resolve_to_public_address, build_settings
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = _post_integration(
        api_client, token, application, build_settings("https://ai.example.com")
    )

    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
@pytest.mark.parametrize("build_settings", [_ollama_settings, _openai_settings])
def test_ai_integration_can_be_saved_with_private_provider_url_when_allowed(
    api_client, data_fixture, settings, build_settings
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = _post_integration(
        api_client, token, application, build_settings("http://127.0.0.1:11434")
    )

    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_type,model,build_settings",
    [
        ("ollama", "llama3", _ollama_settings),
        ("openai", "gpt-4o", lambda url: _openai_settings(f"{url}/v1")),
    ],
)
def test_dispatch_refuses_non_public_provider_url_of_integration(
    data_fixture, settings, ai_provider_server, provider_type, model, build_settings
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    integration = _create_integration(
        user, application, build_settings(ai_provider_server.url)
    )
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False

    with pytest.raises(RuntimeDispatchException) as error:
        _dispatch(integration, provider_type, model)

    assert UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE in str(error.value)
    assert ai_provider_server.received == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_type,model,build_settings,path",
    [
        ("ollama", "llama3", _ollama_settings, "/v1/chat/completions"),
        (
            "openai",
            "gpt-4o",
            lambda url: _openai_settings(f"{url}/v1"),
            "/v1/responses",
        ),
    ],
)
def test_dispatch_reaches_private_provider_url_of_integration_when_allowed(
    data_fixture,
    settings,
    ai_provider_server,
    provider_type,
    model,
    build_settings,
    path,
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(
        user, application, build_settings(ai_provider_server.url)
    )

    result = _dispatch(integration, provider_type, model)

    assert result.data == {"result": "pong"}
    assert ai_provider_server.received == [("POST", path)]


@pytest.mark.django_db
def test_dispatch_refuses_hostname_of_integration_resolving_to_non_public_address(
    data_fixture, resolve_to_public_address, ai_provider_server
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    # The hostname resolves to a public address when the integration is saved.
    integration = _create_integration(
        user,
        application,
        _ollama_settings(f"http://ai.example.com:{ai_provider_server.port}"),
    )

    with (
        patch("baserow.core.utils.get_all_ips", return_value=["127.0.0.1"]),
        pytest.raises(RuntimeDispatchException) as error,
    ):
        _dispatch(integration, "ollama", "llama3")

    assert UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE in str(error.value)
    assert ai_provider_server.received == []


@pytest.mark.django_db
def test_dispatch_reaches_public_provider_url_of_integration(
    data_fixture, resolve_to_public_address, ai_provider_server
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(
        user,
        application,
        _ollama_settings(f"http://ai.example.com:{ai_provider_server.port}"),
    )

    # The client connects to the address that was checked, so the listener stands
    # in for the public host.
    with patch(
        "baserow.core.generative_ai.http.resolve_and_validate_hostname",
        return_value=["127.0.0.1"],
    ) as resolve:
        result = _dispatch(integration, "ollama", "llama3")

    assert result.data == {"result": "pong"}
    resolve.assert_called_once_with("ai.example.com", False)
    assert ai_provider_server.received == [("POST", "/v1/chat/completions")]


@pytest.mark.django_db
def test_dispatch_reaches_private_ollama_host_of_environment(
    data_fixture, settings, ai_provider_server
):
    settings.BASEROW_OLLAMA_HOST = ai_provider_server.url
    settings.BASEROW_OLLAMA_MODELS = ["llama3"]
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(user, application, {})

    result = _dispatch(integration, "ollama", "llama3")

    assert result.data == {"result": "pong"}
    assert ai_provider_server.received == [("POST", "/v1/chat/completions")]


@pytest.mark.django_db
def test_dispatch_reaches_private_openai_base_url_of_environment(
    data_fixture, settings, ai_provider_server
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4o"]
    settings.BASEROW_OPENAI_BASE_URL = f"{ai_provider_server.url}/v1"
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(user, application, {})

    result = _dispatch(integration, "openai", "gpt-4o")

    assert result.data == {"result": "pong"}
    assert ai_provider_server.received == [("POST", "/v1/responses")]


@pytest.mark.django_db
def test_dispatch_reaches_private_ollama_host_of_instance_provider(
    data_fixture, ai_provider_server
):
    _create_provider(None, "ollama", {"host": ai_provider_server.url}, "llama3")
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(user, application, {})

    result = _dispatch(integration, "ollama", "llama3")

    assert result.data == {"result": "pong"}
    assert ai_provider_server.received == [("POST", "/v1/chat/completions")]


@pytest.mark.django_db
def test_dispatch_refuses_non_public_ollama_host_of_workspace_provider(
    data_fixture, ai_provider_server
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    _create_provider(
        application.workspace, "ollama", {"host": ai_provider_server.url}, "llama3"
    )
    integration = _create_integration(user, application, {})

    with pytest.raises(RuntimeDispatchException) as error:
        _dispatch(integration, "ollama", "llama3")

    assert UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE in str(error.value)
    assert ai_provider_server.received == []


@pytest.mark.django_db
def test_dispatch_reaches_private_ollama_host_of_workspace_provider_when_allowed(
    data_fixture, settings, ai_provider_server
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    _create_provider(
        application.workspace, "ollama", {"host": ai_provider_server.url}, "llama3"
    )
    integration = _create_integration(user, application, {})

    result = _dispatch(integration, "ollama", "llama3")

    assert result.data == {"result": "pong"}


@pytest.mark.django_db
def test_dispatch_refuses_non_public_ollama_host_of_legacy_workspace_settings(
    data_fixture, ai_provider_server
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    workspace = application.workspace
    workspace.generative_ai_models_settings = _ollama_settings(ai_provider_server.url)
    workspace.save()
    integration = _create_integration(user, application, {})

    with pytest.raises(RuntimeDispatchException) as error:
        _dispatch(integration, "ollama", "llama3")

    assert UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE in str(error.value)
    assert ai_provider_server.received == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_type,extra_settings",
    [
        ("ollama", {"host": "http://127.0.0.1:11434"}),
        ("ollama", {"host": "http://10.0.0.5:11434"}),
        ("openai", {"base_url": "http://127.0.0.1:8080/v1"}),
        ("openai", {"base_url": "http://169.254.169.254/latest"}),
    ],
)
def test_workspace_provider_cannot_be_saved_with_non_public_url(
    api_client, data_fixture, resolve_to_public_address, provider_type, extra_settings
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    query = f"?workspace_id={workspace.id}"
    public_settings = dict.fromkeys(extra_settings, "https://ai.example.com")

    response = api_client.post(
        reverse("api:ai_provider:list") + query,
        {
            "provider_type": provider_type,
            "api_key": "sk-test",
            "extra_settings": extra_settings,
        },
        format="json",
        **headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INVALID_AI_PROVIDER_SETTINGS"
    assert UNSAFE_AI_PROVIDER_URL_MESSAGE in response.json()["detail"]
    assert not AIProviderConfig.objects.exists()

    response = api_client.post(
        reverse("api:ai_provider:list") + query,
        {
            "provider_type": provider_type,
            "api_key": "sk-test",
            "extra_settings": public_settings,
        },
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_201_CREATED
    provider_id = response.json()["id"]

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider_id}) + query,
        {"api_key": "sk-test", "extra_settings": extra_settings},
        format="json",
        **headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert UNSAFE_AI_PROVIDER_URL_MESSAGE in response.json()["detail"]
    assert AIProviderConfig.objects.get().extra_settings == public_settings


@pytest.mark.django_db
def test_workspace_provider_can_be_saved_with_private_url_when_allowed(
    api_client, data_fixture, settings
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    response = api_client.post(
        reverse("api:ai_provider:list") + f"?workspace_id={workspace.id}",
        {
            "provider_type": "ollama",
            "extra_settings": {"host": "http://127.0.0.1:11434"},
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_201_CREATED


@pytest.mark.django_db
def test_workspace_provider_with_private_url_can_still_be_deactivated(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    provider, _ = _create_provider(
        workspace, "ollama", {"host": "http://127.0.0.1:11434"}, "llama3"
    )

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id})
        + f"?workspace_id={workspace.id}",
        {"is_active": False},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["is_active"] is False


@pytest.mark.django_db
def test_instance_provider_can_be_saved_with_private_url(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token(is_staff=True)

    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "ollama",
            "extra_settings": {"host": "http://127.0.0.1:11434"},
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["extra_settings"] == {"host": "http://127.0.0.1:11434"}


MALFORMED_OLLAMA_HOSTS = [
    "http://a..b:11434",
    "http://.example.com:11434",
    f"http://{'a' * 64}.com:11434",
]


@pytest.mark.django_db
@pytest.mark.parametrize("host", MALFORMED_OLLAMA_HOSTS)
def test_workspace_provider_with_malformed_host_is_left_to_the_connection(
    api_client, data_fixture, host
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    response = api_client.post(
        reverse("api:ai_provider:list") + f"?workspace_id={workspace.id}",
        {"provider_type": "ollama", "extra_settings": {"host": host}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_201_CREATED
    assert AIProviderConfig.objects.get().extra_settings == {"host": host}


@pytest.mark.django_db
@pytest.mark.parametrize("host", MALFORMED_OLLAMA_HOSTS)
def test_ai_integration_with_malformed_host_is_left_to_the_connection(
    data_fixture, host
):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)

    integration = _create_integration(user, application, _ollama_settings(host))

    assert integration.ai_settings["ollama"]["host"] == host


@pytest.mark.django_db
@pytest.mark.parametrize("host", MALFORMED_OLLAMA_HOSTS)
def test_dispatch_refuses_malformed_ollama_host_of_integration(data_fixture, host):
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = _create_integration(user, application, _ollama_settings(host))

    with pytest.raises(RuntimeDispatchException):
        _dispatch(integration, "ollama", "llama3")


def _test_model(api_client, token, model, workspace=None):
    query = f"?workspace_id={workspace.id}" if workspace is not None else ""
    response = api_client.post(
        reverse("api:ai_provider:test_models") + query,
        {"model_ids": [model.id]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    return response.json()["results"][0]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_type,model_identifier,setting,path",
    [
        ("ollama", "llama3", "host", ""),
        ("openai", "gpt-4o", "base_url", "/v1"),
    ],
)
def test_testing_a_workspace_model_refuses_non_public_provider_url(
    api_client,
    data_fixture,
    ai_provider_server,
    provider_type,
    model_identifier,
    setting,
    path,
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    provider, model = _create_provider(
        workspace,
        provider_type,
        {setting: f"{ai_provider_server.url}{path}"},
        model_identifier,
    )
    AIProviderModel.objects.filter(id=model.id).update(
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS]
    )

    result = _test_model(api_client, token, model, workspace)

    assert result["status"] == AI_PROVIDER_TEST_STATUS_FAILURE
    assert result["error"] == UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE
    assert ai_provider_server.received == []


@pytest.mark.django_db
def test_testing_a_workspace_model_reaches_private_provider_url_when_allowed(
    api_client, data_fixture, settings, ai_provider_server
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    _, model = _create_provider(
        workspace, "ollama", {"host": ai_provider_server.url}, "llama3"
    )
    AIProviderModel.objects.filter(id=model.id).update(
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS]
    )

    result = _test_model(api_client, token, model, workspace)

    assert result["status"] == AI_PROVIDER_TEST_STATUS_SUCCESS
    assert ai_provider_server.received == [("POST", "/v1/chat/completions")]


@pytest.mark.django_db
def test_testing_an_instance_model_reaches_private_provider_url(
    api_client, data_fixture, ai_provider_server
):
    _, token = data_fixture.create_user_and_token(is_staff=True)
    _, model = _create_provider(
        None, "ollama", {"host": ai_provider_server.url}, "llama3"
    )
    AIProviderModel.objects.filter(id=model.id).update(
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS]
    )

    result = _test_model(api_client, token, model)

    assert result["status"] == AI_PROVIDER_TEST_STATUS_SUCCESS
    assert ai_provider_server.received == [("POST", "/v1/chat/completions")]


def _uploaded_file():
    ai_file = AIFile(
        name="a.pdf", original_name="a.pdf", size=1, mime_type="application/pdf"
    )
    ai_file.provider_file_id = "file-1"
    return ai_file


@pytest.mark.django_db
def test_openai_file_client_refuses_non_public_base_url_of_workspace(
    ai_provider_server,
):
    openai_type = generative_ai_model_type_registry.get("openai")
    settings_override = _openai_settings(f"{ai_provider_server.url}/v1")["openai"]

    with pytest.raises(Exception) as error:
        openai_type.file_handler.delete_file(_uploaded_file(), None, settings_override)

    assert isinstance(error.value.__cause__, Exception)
    assert str(error.value.__cause__) == UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE
    assert ai_provider_server.received == []


@pytest.mark.django_db
def test_openai_file_client_reaches_private_base_url_of_environment(
    settings, ai_provider_server
):
    settings.BASEROW_OPENAI_API_KEY = "sk-env"
    settings.BASEROW_OPENAI_MODELS = ["gpt-4o"]
    settings.BASEROW_OPENAI_BASE_URL = f"{ai_provider_server.url}/v1"
    openai_type = generative_ai_model_type_registry.get("openai")

    openai_type.file_handler.delete_file(_uploaded_file())

    assert ai_provider_server.received == [("DELETE", "/v1/files/file-1")]


def test_address_validating_provider_closes_and_reopens_its_client():
    provider = AddressValidatingOllamaProvider(base_url="http://ai.example.com/v1")
    model = OpenAIChatModel("llama3", provider=provider)
    first_client = provider.client._client

    async def enter_twice():
        async with model:
            assert not first_client.is_closed
        assert first_client.is_closed
        async with model:
            second_client = provider.client._client
            assert second_client is not first_client
            assert not second_client.is_closed
            assert not second_client.follow_redirects
        return second_client

    second_client = asyncio.run(enter_twice())

    assert second_client.is_closed


class _RedirectingRequestHandler(BaseHTTPRequestHandler):
    """Redirects every request to the server's `redirect_to` URL."""

    def do_GET(self):
        self.server.received.append((self.command, self.path))
        self.send_response(307)
        self.send_header("Location", self.server.redirect_to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def redirecting_server(ai_provider_server):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectingRequestHandler)
    server.received = []
    server.redirect_to = f"{ai_provider_server.url}/v1/models"
    server.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_address_validating_clients_do_not_follow_redirects(
    redirecting_server, ai_provider_server, resolve_to_public_address
):
    url = f"http://{PUBLIC_HOSTNAME}:{redirecting_server.port}/v1/models"

    with (
        patch(
            "baserow.core.generative_ai.http.resolve_and_validate_hostname",
            return_value=["127.0.0.1"],
        ),
        create_address_validating_client() as client,
    ):
        assert not client.follow_redirects
        response = client.get(url)

    assert response.status_code == 307
    assert redirecting_server.received == [("GET", "/v1/models")]
    assert ai_provider_server.received == []


def test_address_validating_clients_check_the_address_of_every_request(
    redirecting_server, ai_provider_server
):
    def resolve(hostname, allow_private):
        if hostname == PUBLIC_HOSTNAME:
            return ["127.0.0.1"]
        raise ValueError(hostname)

    url = f"http://{PUBLIC_HOSTNAME}:{redirecting_server.port}/v1/models"

    async def get_following_redirects():
        async with create_address_validating_async_client() as client:
            assert not client.follow_redirects
            return await client.get(url, follow_redirects=True)

    with patch(
        "baserow.core.generative_ai.http.resolve_and_validate_hostname",
        side_effect=resolve,
    ):
        with pytest.raises(UnsafeAIProviderAddress):
            asyncio.run(get_following_redirects())
        with (
            create_address_validating_client() as client,
            pytest.raises(UnsafeAIProviderAddress),
        ):
            client.get(url, follow_redirects=True)

    assert redirecting_server.received == [("GET", "/v1/models")] * 2
    assert ai_provider_server.received == []
