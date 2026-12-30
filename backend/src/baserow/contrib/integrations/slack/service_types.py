import time
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.utils.translation import gettext as _

from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger
from requests import exceptions as request_exceptions
from rest_framework import serializers

from advocate.exceptions import UnacceptableAddressException
from baserow.contrib.integrations.slack.constants import (
    SLACK_INVALID_AUTH,
    SLACK_NO_TEXT,
)
from baserow.contrib.integrations.slack.integration_types import SlackBotIntegrationType
from baserow.contrib.integrations.slack.models import SlackWriteMessageService
from baserow.contrib.integrations.utils import send_http_request
from baserow.core.fields import is_unreadable_secret
from baserow.core.formula import BaserowFormulaObject
from baserow.core.formula.validator import ensure_string
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.exceptions import (
    AddressNotAllowedDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    ResponseTooLargeDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.registries import DispatchTypes, ServiceType
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict

SLACK_REQUEST_TIMEOUT_SECONDS = 10


class SlackWriteMessageServiceType(ServiceType):
    type = "slack_write_message"
    model_class = SlackWriteMessageService
    dispatch_types = [DispatchTypes.ACTION]
    is_external = True
    integration_type = SlackBotIntegrationType.type

    allowed_fields = ["integration_id", "channel", "text"]
    serializer_field_names = ["integration_id", "channel", "text"]
    # A published page only checks that the action has a bot. The channel and
    # the message are read by the dispatch, on the server.
    public_serializer_field_names = ["integration_id"]
    simple_formula_fields = ["text"]

    def get_configuration_errors(
        self, service: SlackWriteMessageService
    ) -> dict[str, str]:
        return {} if service.channel else {"channel": "required"}

    class SerializedDict(ServiceDict):
        channel: str
        text: BaserowFormulaObject

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "integration_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The id of the Slack bot integration.",
            ),
            "channel": serializers.CharField(
                help_text=SlackWriteMessageService._meta.get_field("channel").help_text,
                # Refused here rather than by the insert, which answers 500.
                max_length=SlackWriteMessageService._meta.get_field(
                    "channel"
                ).max_length,
                allow_blank=True,
                required=False,
                default="",
            ),
            "text": FormulaSerializerField(
                help_text=SlackWriteMessageService._meta.get_field("text").help_text
            ),
        }

    @property
    def public_serializer_field_overrides(self):
        # Of this type's own fields, the "public" serializer only has the
        # integration id, so it only takes that override.
        return {"integration_id": self.serializer_field_overrides["integration_id"]}

    def formulas_to_resolve(
        self, service: SlackWriteMessageService
    ) -> list[FormulaToResolve]:
        return [
            FormulaToResolve(
                "text",
                service.text,
                ensure_string,
                'property "text"',
            ),
        ]

    def dispatch_data(
        self,
        service: SlackWriteMessageService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Dispatches the Slack write message service by sending a message to the
        specified Slack channel using the Slack API.

        :param service: The SlackWriteMessageService instance to be dispatched.
        :param resolved_values: A dictionary containing the resolved values for the
            service's fields, including the message text.
        :param dispatch_context: The context in which the dispatch is occurring.
        :return: A dictionary containing the response data from the Slack API.
        :raises ServiceImproperlyConfiguredDispatchException: If the integration is
            not a Slack bot, or is one with no token or one that can't be read.
        :raises RuntimeDispatchException: If the request to Slack failed on the way.
        :raises UnexpectedDispatchException: If there's an error after the HTTP request.
        :raises RemoteRefusedDispatchException: If Slack refused the message.
        :raises RemoteBusyDispatchException: If Slack asked for it to be sent later.
        """

        # Refused before the request, so the click is not charged for it.
        if service.integration.get_type().type != self.integration_type:
            raise ServiceImproperlyConfiguredDispatchException(
                "The integration of this action is not a Slack bot."
            )
        token = service.integration.specific.token
        if not token:
            raise ServiceImproperlyConfiguredDispatchException(
                "This Slack bot has no token. Add a new bot with its token, or "
                "paste one into this bot, before this action can post."
            )
        if is_unreadable_secret(token):
            raise ServiceImproperlyConfiguredDispatchException(
                "The token of this Slack bot can't be read. Enter it again in the "
                "integration."
            )

        # One deadline for the whole exchange, the body included, so a slow
        # endpoint cannot hold the click, or the lock that guards its row.
        deadline = (
            time.monotonic()
            + SLACK_REQUEST_TIMEOUT_SECONDS * dispatch_context.external_request_timeouts
        )
        try:
            response = send_http_request(
                method="POST",
                url=f"{settings.INTEGRATIONS_SLACK_API_URL}/chat.postMessage",
                headers={"Authorization": f"Bearer {token}"},
                # In the body, not the query string: the channel and the
                # resolved message are row data, and a query string is what
                # every proxy on the way out writes to its access log.
                data={
                    "channel": f"#{service.channel}",
                    "text": resolved_values["text"],
                },
                deadline=deadline,
                operation_timeout=SLACK_REQUEST_TIMEOUT_SECONDS,
                # `chat.postMessage` answers directly, so the token is only
                # sent to the address that was configured.
                allow_redirects=False,
            )
        except ResponseTooLargeDispatchException:
            # Names no address, so it travels as it is.
            raise
        except UnacceptableAddressException as e:
            # Nothing was sent, so this click is not charged for it.
            raise AddressNotAllowedDispatchException(
                f"Invalid URL: {settings.INTEGRATIONS_SLACK_API_URL}"
            ) from e
        except request_exceptions.RequestException as e:
            # Not `str(e)`: it can repeat back what was sent, and this
            # request carries the resolved message. Also catches requests' own
            # ConnectionError, which is not the builtin.
            raise RuntimeDispatchException(
                f"The request to {settings.INTEGRATIONS_SLACK_API_URL} failed: "
                f"{type(e).__name__}."
            ) from e
        except (SoftTimeLimitExceeded, TimeLimitExceeded):
            raise
        except Exception as e:
            # Not `logger.exception`: loguru prints the frame locals, and this
            # frame holds the bot token.
            logger.error(
                "Error while dispatching the Slack message: {exception}.",
                exception=type(e).__name__,
            )
            raise UnexpectedDispatchException(
                f"Unknown error: {type(e).__name__}"
            ) from e

        try:
            response_data = response.json()
        except ValueError as e:
            # The endpoint is configurable, so the answer can be a proxy's
            # HTML or a redirect body rather than anything Slack sends.
            raise RemoteRefusedDispatchException(
                "The answer was not in the shape Slack replies with."
            ) from e

        # Valid JSON, but not an object at all.
        if not isinstance(response_data, dict):
            raise RemoteRefusedDispatchException(
                "The answer was not in the shape Slack replies with."
            )

        if not response_data.get("ok", False):
            # The common codes. Full list:
            # https://docs.slack.dev/reference/methods/chat.postMessage/
            misconfigured_service_error_codes = {
                "no_text": SLACK_NO_TEXT,
                "invalid_auth": SLACK_INVALID_AUTH,
                "channel_not_found": "The channel #{channel} was not found.",
                "not_in_channel": "Your app has not been invited to channel #{channel}.",
                "rate_limited": "Your app has sent too many requests in a "
                "short period of time.",
                "default": "An unknown error occurred while sending the message, "
                "the error code was: {error_code}",
            }
            error_code = response_data.get("error")
            # Anything but a string cannot key the table, and must not be
            # repeated into the message either.
            if not isinstance(error_code, str):
                error_code = "unknown"
            misconfigured_service_message = misconfigured_service_error_codes.get(
                error_code, misconfigured_service_error_codes["default"]
            ).format(channel=service.channel, error_code=error_code)
            # The post was made, so the click is charged for it.
            if error_code == "rate_limited":
                # Slack asks for the message to be sent again later, so the
                # automation runner may retry it.
                raise RemoteBusyDispatchException(misconfigured_service_message)
            raise RemoteRefusedDispatchException(misconfigured_service_message)
        return {"data": response_data}

    def dispatch_transform(self, data):
        # Left wrapped, and `generate_schema` describes the wrapper, so the
        # path the data explorer offers resolves against what a dispatch
        # stores. Unwrapping instead would mean migrating every sample an
        # earlier version wrote.
        return DispatchResult(data=data)

    def max_dispatch_seconds(self, service: SlackWriteMessageService) -> int:
        # For a click, whose request gets one timeout in all. The watchdog
        # hangs up at the deadline; should the hang-up land late, a read
        # already waiting still stops within `operation_timeout`, the whole
        # timeout at most, so doubling covers it, and an address lookup,
        # which no timeout bounds.
        return SLACK_REQUEST_TIMEOUT_SECONDS * 2

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).select_related("integration")

    def get_schema_name(self, service: SlackWriteMessageService) -> str:
        return f"SlackWriteMessage{service.id}Schema"

    def generate_schema(
        self,
        service: SlackWriteMessageService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Generates a JSON schema for the Slack write message service.

        :param service: The SlackWriteMessageService instance for which to generate the
            schema.
        :param allowed_fields: An optional list of fields to include in the schema.
        :return: A dictionary representing the JSON schema of the service.
        """

        # `ts` is the message reference, for threading and updating. Under
        # `data`, because that is where the dispatch puts them.
        answer = {
            "ok": {"type": "boolean", "title": _("OK")},
            "channel": {"type": "string", "title": _("Channel")},
            "ts": {"type": "string", "title": _("Message timestamp")},
        }
        # `allowed_fields` names first-level properties, which since the
        # wrapper means `data` and nothing else: `extract_properties` returns
        # `path[0]`, and every path into this answer starts there. Filtering
        # the names inside it would match nothing any caller can send.
        properties = {}
        if allowed_fields is None or "data" in allowed_fields:
            properties["data"] = {
                "type": "object",
                "title": _("Data"),
                "properties": answer,
            }
        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }
