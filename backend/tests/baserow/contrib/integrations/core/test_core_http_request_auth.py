"""
Requests sent with the key of an HTTP authentication integration.
"""

from contextlib import contextmanager
from unittest.mock import Mock, patch

from django.urls import reverse

import pytest
from requests import exceptions as request_exceptions

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.builder.data_sources.service import DataSourceService
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.elements.service import ElementService
from baserow.contrib.builder.workflow_actions.registries import (
    builder_workflow_action_type_registry,
)
from baserow.contrib.builder.workflow_actions.service import (
    BuilderWorkflowActionService,
)
from baserow.contrib.database.application_types import DatabaseApplicationType
from baserow.contrib.database.workflow_actions.registries import (
    database_workflow_action_type_registry,
)
from baserow.contrib.integrations.core.integration_types import (
    HTTPAuthIntegrationType,
)
from baserow.contrib.integrations.core.models import (
    CoreHTTPDataSourceService,
    CoreHTTPRequestService,
    HTTPHeader,
)
from baserow.contrib.integrations.core.service_types import (
    CoreHTTPDataSourceServiceType,
    CoreHTTPRequestServiceType,
)
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.services.exceptions import (
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.trash.handler import TrashHandler
from baserow.test_utils.pytest_conftest import FakeDispatchContext

BASE_URL = "https://api.example.com/v1"


@contextmanager
def mock_send():
    response = Mock(status_code=200, headers={"Content-Type": "application/json"})
    response.json.return_value = {"ok": True}
    response.text = '{"ok": true}'
    with patch(
        "baserow.contrib.integrations.core.service_types.send_http_request",
        return_value=response,
    ) as mock_request:
        yield mock_request


def _service(data_fixture, model_class=CoreHTTPRequestService, **kwargs):
    integration = kwargs.pop("integration", None)
    if integration is None:
        integration = data_fixture.create_http_auth_integration(
            **kwargs.pop("integration_args", {})
        )
    kwargs.setdefault("url", "'/users'")
    return data_fixture.create_service(model_class, integration=integration, **kwargs)


def test_the_http_services_take_an_optional_http_auth_integration():
    for service_type in (CoreHTTPRequestServiceType(), CoreHTTPDataSourceServiceType()):
        assert service_type.integration_type == HTTPAuthIntegrationType.type
        assert service_type.integration_is_optional
        assert not service_type.requires_integration(service_type.model_class())
        assert "integration_id" in service_type.request_serializer_field_names


@pytest.mark.django_db
def test_the_key_is_added_and_the_path_joined_to_the_base_url(data_fixture):
    service = _service(data_fixture)
    HTTPHeader.objects.create(
        service=service, key="Authorization", value="'Bearer typed'"
    )

    with mock_send() as mock_request:
        service.get_type().dispatch(service, FakeDispatchContext())

    kwargs = mock_request.call_args.kwargs
    assert kwargs["url"] == f"{BASE_URL}/users"
    assert kwargs["headers"]["Authorization"] == "Bearer secret-key"
    assert kwargs["redirects_stay_on_base_url"] == BASE_URL
    assert kwargs["send_netrc_credentials"] is False


@pytest.mark.django_db
def test_the_data_source_sends_the_key_too(data_fixture):
    service = _service(
        data_fixture,
        CoreHTTPDataSourceService,
        integration_args={"auth_type": "query", "key_name": "api_key"},
        timeout=10,
    )

    with mock_send() as mock_request:
        service.get_type().dispatch(service, FakeDispatchContext())

    kwargs = mock_request.call_args.kwargs
    assert kwargs["url"] == f"{BASE_URL}/users"
    assert kwargs["params"] == {"api_key": "secret-key"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "model_class", [CoreHTTPRequestService, CoreHTTPDataSourceService]
)
def test_an_empty_url_calls_the_base_url(data_fixture, model_class):
    service = _service(data_fixture, model_class, url="", timeout=10)

    assert service.get_type().get_configuration_errors(service) == {}
    with mock_send() as mock_request:
        service.get_type().dispatch(service, FakeDispatchContext())

    assert mock_request.call_args.kwargs["url"] == BASE_URL


@pytest.mark.django_db
def test_without_an_integration_the_url_is_required(data_fixture):
    service = data_fixture.create_core_http_request_service(url="")

    assert service.get_type().get_configuration_errors(service) == {"url": "required"}


@pytest.mark.django_db
def test_a_space_in_the_url_is_sent_encoded(data_fixture):
    service = _service(data_fixture, url="'/search?q=hello world'")

    with mock_send() as mock_request:
        service.get_type().dispatch(service, FakeDispatchContext())

    assert mock_request.call_args.kwargs["url"] == f"{BASE_URL}/search?q=hello%20world"


@pytest.mark.django_db
def test_without_an_integration_nothing_changes(data_fixture):
    service = data_fixture.create_core_http_request_service(
        url="'https://example.notexist/users'"
    )

    assert service.integration is None
    with mock_send() as mock_request:
        service.get_type().dispatch(service, FakeDispatchContext())

    kwargs = mock_request.call_args.kwargs
    assert kwargs["url"] == "https://example.notexist/users"
    assert "redirects_stay_on_base_url" not in kwargs
    assert "send_netrc_credentials" not in kwargs


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    ["'https://evil.example.com/users'", "'https://api.example.com/v2'", "'/../x'"],
)
def test_a_url_off_the_base_url_is_refused_before_sending(data_fixture, url):
    service = _service(data_fixture, url=url)

    with mock_send() as mock_request:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())

    mock_request.assert_not_called()
    assert "secret-key" not in str(exc.value)


@pytest.mark.django_db
def test_an_integration_without_a_key_sends_nothing(data_fixture):
    service = _service(data_fixture, integration_args={"key": ""})

    with mock_send() as mock_request:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())

    mock_request.assert_not_called()
    assert ServiceHandler().get_configuration_errors(service) == {
        "integration_id": "invalid"
    }


@pytest.mark.django_db
def test_a_trashed_integration_sends_nothing(data_fixture):
    user = data_fixture.create_user()
    integration = data_fixture.create_http_auth_integration(user=user)
    service = _service(data_fixture, integration=integration)
    TrashHandler.trash(
        user, integration.application.workspace, integration.application, integration
    )
    service.refresh_from_db()

    with mock_send() as mock_request:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException):
            ServiceHandler().dispatch_service(service, FakeDispatchContext())

    mock_request.assert_not_called()


@pytest.mark.django_db
def test_a_new_data_source_starts_without_authentication(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    data_fixture.create_http_auth_integration(application=builder)
    page = data_fixture.create_builder_page(builder=builder)

    data_source = DataSourceService().create_data_source(
        user, service_type=CoreHTTPDataSourceServiceType(), page=page
    )

    assert data_source.service.integration_id is None


@pytest.mark.django_db
def test_a_data_source_can_pick_an_http_auth_integration(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_http_auth_integration(application=builder)
    page = data_fixture.create_builder_page(builder=builder)

    data_source = DataSourceService().create_data_source(
        user,
        service_type=CoreHTTPDataSourceServiceType(),
        page=page,
        integration_id=integration.id,
    )

    assert data_source.service.integration_id == integration.id


@pytest.mark.django_db
def test_another_kind_of_integration_is_refused(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    smtp = data_fixture.create_smtp_integration(application=builder)
    page = data_fixture.create_builder_page(builder=builder)

    with pytest.raises(RequestBodyValidationException) as exc:
        DataSourceService().create_data_source(
            user,
            service_type=CoreHTTPDataSourceServiceType(),
            page=page,
            integration_id=smtp.id,
        )

    assert "integration_id" in exc.value.detail["detail"]


@pytest.mark.django_db
def test_an_integration_of_another_application_is_refused(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    other = data_fixture.create_http_auth_integration(user=user)
    page = data_fixture.create_builder_page(builder=builder)

    with pytest.raises(RequestBodyValidationException):
        DataSourceService().create_data_source(
            user,
            service_type=CoreHTTPDataSourceServiceType(),
            page=page,
            integration_id=other.id,
        )


@pytest.mark.django_db
def test_database_button_actions_can_use_http_auth_integrations():
    action_type = database_workflow_action_type_registry.get("http_request")

    assert action_type.allowed_integration_types == [HTTPAuthIntegrationType.type]
    assert DatabaseApplicationType().supports_integration_type(
        HTTPAuthIntegrationType()
    )


@pytest.mark.django_db
def test_the_key_isnt_part_of_any_formula(data_fixture):
    service = _service(data_fixture)

    formulas = list(service.get_type().formula_generator(service))
    serialized = service.get_type().export_serialized(service)

    assert not any("secret-key" in str(formula) for formula in formulas)
    assert "secret-key" not in str(serialized)
    assert serialized["integration_id"] == service.integration_id
    assert IntegrationHandler().get_integration(service.integration_id)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "failure,exception",
    [
        (request_exceptions.ConnectionError, RuntimeDispatchException),
        (ValueError, UnexpectedDispatchException),
    ],
)
def test_a_failure_quoting_the_url_doesnt_show_the_key(
    data_fixture, failure, exception
):
    service = _service(
        data_fixture,
        integration_args={"auth_type": "query", "key_name": "api_key"},
    )

    with patch(
        "baserow.contrib.integrations.core.service_types.send_http_request",
        side_effect=failure(
            "Max retries exceeded with url: /v1/users?api_key=secret-key"
        ),
    ):
        with pytest.raises(exception) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "secret-key" not in str(exc.value)
    assert "api_key=[hidden]" in str(exc.value)


@pytest.mark.parametrize(
    "service_type", [CoreHTTPRequestServiceType(), CoreHTTPDataSourceServiceType()]
)
def test_the_integration_can_be_set_through_the_api(service_type):
    serializer = service_type.get_serializer_class(request_serializer=True)()

    assert not serializer.fields["integration_id"].read_only


@pytest.mark.django_db
def test_a_builder_action_saves_and_clears_its_http_authentication(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_http_auth_integration(application=builder)
    page = data_fixture.create_builder_page(builder=builder)
    button = ElementService().create_element(
        user, element_type_registry.get("button"), page=page
    )
    action = BuilderWorkflowActionService().create_workflow_action(
        user,
        builder_workflow_action_type_registry.get("http_request"),
        page=page,
        element_id=button.id,
        event="click",
    )
    url = reverse(
        "api:builder:workflow_action:item", kwargs={"workflow_action_id": action.id}
    )

    response = api_client.patch(
        url,
        {"service": {"integration_id": integration.id}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    action.service.refresh_from_db()
    assert action.service.integration_id == integration.id

    response = api_client.patch(
        url,
        {"service": {"integration_id": None}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    action.service.refresh_from_db()
    assert action.service.integration_id is None
