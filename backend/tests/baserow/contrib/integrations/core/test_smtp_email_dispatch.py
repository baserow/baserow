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


def _email_action(data_fixture, surface, host):
    def email_service(application):
        integration = data_fixture.create_smtp_integration(
            application=application, host=host, port=2525, use_tls=False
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

    return action, context


@pytest.mark.django_db
@pytest.mark.parametrize("surface", ["builder", "automation"])
def test_email_action_requires_a_public_address_for_unlisted_hosts(
    data_fixture, settings, surface
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False
    settings.INTEGRATIONS_ALLOWED_SMTP_HOSTS = {"smtp.example.com"}
    action, context = _email_action(data_fixture, surface, "other.smtp.example.com")

    with (
        patch("baserow.core.utils.get_all_ips", return_value=["10.0.0.5"]) as resolve,
        patch("socket.create_connection", side_effect=AssertionError) as connect,
        pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="public address"
        ),
    ):
        action.get_type().dispatch(action, context)

    resolve.assert_called_once_with("other.smtp.example.com")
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
@pytest.mark.parametrize("surface", ["builder", "automation"])
@pytest.mark.parametrize(
    "allow_private,host", [(True, "10.0.0.5"), (False, "SMTP.example.com")]
)
def test_email_action_sends_through_an_allowed_host(
    data_fixture, settings, surface, allow_private, host
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = allow_private
    settings.INTEGRATIONS_ALLOWED_SMTP_HOSTS = {"smtp.example.com"}
    action, context = _email_action(data_fixture, surface, host)

    with (
        patch("baserow.core.utils.get_all_ips", return_value=["10.0.0.5"]),
        patch("socket.create_connection") as connect,
        patch("smtplib.SMTP.sendmail") as sendmail,
    ):
        connect.return_value.makefile.return_value.readline.side_effect = [
            b"220 Ready\r\n",
            b"221 Bye\r\n",
        ]
        result = action.get_type().dispatch(action, context)

    assert connect.call_args.args[0] == (host, 2525)
    sendmail.assert_called_once()
    assert result.data == {"success": 1}
