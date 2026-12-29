from unittest.mock import patch

from django.http import HttpRequest

import pytest

from baserow.contrib.automation.automation_dispatch_context import (
    AutomationDispatchContext,
)
from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.workflow_actions.models import CoreSMTPEmailWorkflowAction
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.test_utils.pytest_conftest import FakeDispatchContext


@pytest.mark.django_db
@pytest.mark.parametrize("surface", ["builder", "automation"])
def test_email_action_respects_the_instance_address_setting(
    data_fixture, settings, surface
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False

    def email_service(application):
        integration = data_fixture.create_smtp_integration(
            application=application, host="smtp.example.com"
        )
        return data_fixture.create_core_smtp_email_service(integration=integration)

    if surface == "builder":
        page = data_fixture.create_builder_page()
        action = data_fixture.create_builder_workflow_service_action(
            CoreSMTPEmailWorkflowAction, page=page, service=email_service(page.builder)
        )
        context = BuilderDispatchContext(HttpRequest(), page, workflow_action=action)
    else:
        workflow = data_fixture.create_automation_workflow()
        action = data_fixture.create_automation_node(
            type="smtp_email",
            workflow=workflow,
            service=email_service(workflow.automation),
        )
        context = AutomationDispatchContext(workflow, None)

    with (
        patch("baserow.core.utils.get_all_ips", return_value=["10.0.0.5"]) as resolve,
        patch("socket.create_connection", side_effect=AssertionError) as connect,
        pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="public address"
        ),
    ):
        action.get_type().dispatch(action, context)

    resolve.assert_called_once_with("smtp.example.com")
    connect.assert_not_called()


@pytest.mark.django_db
def test_smtp_integration_requires_its_own_host(data_fixture, settings):
    settings.EMAIL_HOST = "instance.example.com"
    integration = data_fixture.create_smtp_integration(host="")
    service = data_fixture.create_core_smtp_email_service(integration=integration)

    with (
        patch(
            "baserow.contrib.integrations.core.service_types.get_connection"
        ) as connect,
        pytest.raises(ServiceImproperlyConfiguredDispatchException),
    ):
        service.get_type().dispatch(service, FakeDispatchContext())

    connect.assert_not_called()


@pytest.mark.django_db
def test_smtp_uses_the_configured_host_when_private_addresses_are_allowed(
    data_fixture, settings
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    integration = data_fixture.create_smtp_integration(
        host="10.0.0.5", port=2525, use_tls=False
    )
    service = data_fixture.create_core_smtp_email_service(integration=integration)
    with (
        patch("socket.create_connection") as connect,
        patch("smtplib.SMTP.sendmail") as sendmail,
    ):
        connect.return_value.makefile.return_value.readline.side_effect = [
            b"220 Ready\r\n",
            b"221 Bye\r\n",
        ]
        result = service.get_type().dispatch(service, FakeDispatchContext())

    assert connect.call_args.args[0] == ("10.0.0.5", 2525)
    sendmail.assert_called_once()
    assert result.data == {"success": 1}
