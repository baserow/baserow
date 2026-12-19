import csv
import io
import json
import random
import re
import socket
import time
import uuid
from datetime import MINYEAR, UTC, datetime, timedelta
from functools import partial
from smtplib import (
    SMTPAuthenticationError,
    SMTPConnectError,
    SMTPNotSupportedError,
    SMTPServerDisconnected,
)
from typing import TYPE_CHECKING, Any, Callable, Dict, Generator, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import IntegrityError, router, transaction
from django.db.models import Q, QuerySet
from django.urls import path
from django.utils import timezone
from django.utils.translation import gettext as _

from genson import SchemaBuilder
from loguru import logger
from requests import exceptions as request_exceptions
from rest_framework import serializers

from advocate.connection import UnacceptableAddressException
from baserow.config.celery import app as celery_app
from baserow.contrib.integrations.core.api.inbound_email.views import (
    CoreInboundEmailWebhookView,
)
from baserow.contrib.integrations.core.api.webhooks.views import CoreHTTPTriggerView
from baserow.contrib.integrations.core.constants import (
    BODY_TYPE,
    CSV_FILE_READER_INPUT_TYPE,
    HTTP_DATA_SOURCE_DEFAULT_RESULT_LIMIT,
    HTTP_DATA_SOURCE_MAX_RESULT_LIMIT,
    HTTP_DATA_SOURCE_SAMPLE_RESPONSE_LIST_LENGTH,
    HTTP_DATA_SOURCE_TIMEOUT_DEFAULT,
    HTTP_DATA_SOURCE_TIMEOUT_MAX,
    HTTP_METHOD,
    PERIODIC_INTERVAL_CHOICES,
    PERIODIC_INTERVAL_MINUTE,
    PERIODIC_TIMEZONE_DEFAULT,
    RESPONSE_BODY_TYPE,
    SMTP_EMAIL_TIMEOUT,
    WAIT_MODE,
    WAIT_TIMEZONE_DEFAULT,
    WAIT_UNTIL_JITTER_FRACTION,
)
from baserow.contrib.integrations.core.exceptions import (
    CoreHTTPTriggerServiceDoesNotExist,
    CoreHTTPTriggerServiceMethodNotAllowed,
    CoreInboundEmailTriggerServiceDoesNotExist,
)
from baserow.contrib.integrations.core.http_auth import (
    URLNotOnBaseURL,
    apply_http_auth,
    hide_key,
    join_url,
)
from baserow.contrib.integrations.core.inbound_email import (
    InboundEmail,
    InboundEmailAddress,
)
from baserow.contrib.integrations.core.integration_types import (
    HTTPAuthIntegrationType,
    SMTPIntegrationType,
)
from baserow.contrib.integrations.core.models import (
    CoreCSVFileReaderService,
    CoreGotoService,
    CoreHTTPDataSourceService,
    CoreHTTPRequestService,
    CoreHTTPTriggerService,
    CoreInboundEmailTriggerService,
    CoreIteratorService,
    CoreManualTriggerService,
    CorePeriodicService,
    CoreResponseHeader,
    CoreResponseService,
    CoreRouterService,
    CoreRouterServiceEdge,
    CoreSMTPEmailService,
    CoreStartWorkflowService,
    CoreWaitService,
    HTTPAuthIntegration,
    HTTPFormData,
    HTTPHeader,
    HTTPQueryParam,
    SMTPIntegration,
    generate_inbound_email_token,
)
from baserow.contrib.integrations.core.utils import (
    calculate_next_periodic_run,
    is_text_media_type,
)
from baserow.contrib.integrations.utils import (
    send_http_request,
)
from baserow.core.datetime import get_timezones
from baserow.core.deferred_callbacks import (
    is_deferred_callback_context_active,
    register_deferred_callback,
)
from baserow.core.emails import can_deliver_emails
from baserow.core.exceptions import PermissionException
from baserow.core.fields import is_unreadable_secret
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.formula.types import (
    BASEROW_FORMULA_MODE_ADVANCED,
    BASEROW_FORMULA_MODE_RAW,
    BaserowFormulaObject,
)
from baserow.core.formula.validator import (
    ensure_array,
    ensure_boolean,
    ensure_datetime,
    ensure_deserialized_json,
    ensure_email,
    ensure_file,
    ensure_integer,
    ensure_json_serializable,
    ensure_string,
)
from baserow.core.registries import ImportExportConfig
from baserow.core.registry import Instance
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.exceptions import (
    AddressNotAllowedDispatchException,
    InvalidContextContentDispatchException,
    RedirectNotAllowedDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    ServiceMisconfigured,
    UnexpectedDispatchException,
    UnreachableAddressDispatchException,
)
from baserow.core.services.models import Service
from baserow.core.services.registries import (
    DispatchTypes,
    ListServiceTypeMixin,
    ServiceType,
    TriggerServiceTypeMixin,
)
from baserow.core.services.types import (
    DispatchResult,
    FormulaToResolve,
    PendingDispatch,
    ServiceDict,
)
from baserow.core.utils import remove_null_characters
from baserow.version import VERSION as BASEROW_VERSION

if TYPE_CHECKING:
    from baserow.contrib.automation.history.models import AutomationWorkflowHistory
    from baserow.contrib.automation.workflows.models import AutomationWorkflow

# Captures potential runtime formula function calls, e.g. `get(`, `concat(`, etc.
# The captured name is checked against the runtime function registry so that
# literal text like `foo(` (which isn't a real function) doesn't match. Function
# names are case-insensitive, so the name is lowercased before the lookup.
RE_FORMULA_FUNCTION = re.compile(r"\b([a-zA-Z_]+)\s*\(")


def ensure_http_status_code(value: Any) -> int:
    status_code = ensure_integer(value)
    if not 100 <= status_code <= 599:
        raise ValidationError("The value must be between 100 and 599.")
    return status_code


def ensure_http_header_value(value: Any) -> str:
    value = ensure_string(value)
    if "\r" in value or "\n" in value:
        raise ValidationError(
            "Header values cannot contain carriage returns or newlines."
        )
    return value


class CoreServiceType(ServiceType):
    """
    The base class for all core service types. Currently only used
    as a way to differentiate core and non-core service types.
    """


class CoreHTTPRequestServiceType(CoreServiceType):
    type = "http_request"
    model_class = CoreHTTPRequestService
    dispatch_types = [DispatchTypes.ACTION]
    is_external = True
    # An HTTP authentication integration keeps the key of the API, which the
    # server adds when the request is sent. Without one the request goes out
    # with only what the form sets.
    integration_type = HTTPAuthIntegrationType.type
    integration_is_optional = True

    # Where a credential typed on the request itself can sit, rather than in an
    # HTTP authentication integration. Which header or field holds it is not
    # knowable: every value goes rather than a guess at the secret one, unless
    # it only points at data such as an action input. The keys stay, so an
    # import says what has to be entered again. `url` is not here, since
    # blanking it leaves an action that names nothing at all; a key in its
    # query string is the one placement an export still carries.
    sensitive_fields = ["headers", "query_params", "form_data", "body_content"]

    allowed_fields = [
        "integration_id",
        "http_method",
        "url",
        "body_type",
        "body_content",
        "timeout",
    ]

    _serializer_field_names = [
        "integration_id",
        "http_method",
        "url",
        "headers",
        "query_params",
        "form_data",
        "body_type",
        "body_content",
        "timeout",
    ]

    request_serializer_field_names = [
        "integration_id",
        "http_method",
        "url",
        "headers",
        "query_params",
        "form_data",
        "body_type",
        "body_content",
        "timeout",
    ]

    class SerializedDict(ServiceDict):
        http_method: str
        url: str
        headers: List[Dict[str, str]]
        query_params: List[Dict[str, str]]
        form_data: List[Dict[str, str]]
        body_type: str
        body_content: str
        timeout: int

    simple_formula_fields = ["body_content", "url"]

    @property
    def serializer_field_names(self):
        return self._serializer_field_names + self.default_serializer_field_names

    @property
    def serializer_field_overrides(self):
        from baserow.contrib.integrations.core.api.serializers import (
            HTTPFormDataSerializer,
            HTTPHeaderSerializer,
            HTTPQueryParamSerializer,
        )
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "integration_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The id of the HTTP authentication integration whose "
                "key is sent with the request, or null to send none.",
            ),
            "http_method": serializers.ChoiceField(
                choices=HTTP_METHOD.choices,
                help_text=CoreHTTPRequestService._meta.get_field(
                    "http_method"
                ).help_text,
                required=False,
                default=HTTP_METHOD.GET,
            ),
            "url": FormulaSerializerField(
                help_text=CoreHTTPRequestService._meta.get_field("url").help_text,
                default="",
            ),
            "body_type": serializers.ChoiceField(
                choices=BODY_TYPE.choices,
                help_text=CoreHTTPRequestService._meta.get_field("body_type").help_text,
                required=False,
                default=BODY_TYPE.NONE,
            ),
            "body_content": FormulaSerializerField(
                help_text=CoreHTTPRequestService._meta.get_field(
                    "body_content"
                ).help_text,
                default="",
            ),
            "headers": HTTPHeaderSerializer(
                many=True,
                required=False,
                help_text="The headers for the request.",
            ),
            "query_params": HTTPQueryParamSerializer(
                many=True,
                required=False,
                help_text="The query params for the request.",
            ),
            "form_data": HTTPFormDataSerializer(
                many=True,
                required=False,
                help_text="The form data for the request.",
            ),
            "timeout": serializers.IntegerField(
                required=False,
                min_value=1,
                max_value=120,
                help_text=CoreHTTPRequestService._meta.get_field("timeout").help_text,
            ),
        }

    def after_create(
        self,
        instance: CoreHTTPRequestService,
        values: Dict,
    ):
        """Handles related fields"""

        if "form_data" in values:
            bulk_form_data = []
            # Bulk delete the existing ones on the service.
            instance.form_data.all().delete()

            for fdata in values["form_data"]:
                bulk_form_data.append(
                    HTTPFormData(
                        service=instance,
                        key=fdata["key"],
                        value=fdata["value"],
                    )
                )

            HTTPFormData.objects.bulk_create(bulk_form_data)

        if "headers" in values:
            bulk_headers = []
            # Bulk delete the existing headers on the service.
            instance.headers.all().delete()

            for header in values["headers"]:
                bulk_headers.append(
                    HTTPHeader(
                        service=instance,
                        key=header["key"],
                        value=header["value"],
                    )
                )

            HTTPHeader.objects.bulk_create(bulk_headers)

        if "query_params" in values:
            bulk_query_params = []
            # Bulk delete the existing headers on the service.
            instance.query_params.all().delete()

            for header in values["query_params"]:
                bulk_query_params.append(
                    HTTPQueryParam(
                        service=instance,
                        key=header["key"],
                        value=header["value"],
                    )
                )

            HTTPQueryParam.objects.bulk_create(bulk_query_params)

    def after_update(
        self,
        instance,
        values,
        changes: Dict[str, Tuple],
    ):
        return self.after_create(instance, values)

    def export_prepared_values(self, instance: Service) -> dict[str, Any]:
        values = super().export_prepared_values(instance)
        # Headers, query params and form data live on related models (rebuilt in
        # `after_create`), so the base export - which only reads `allowed_fields` -
        # misses them. Capture them in the same shape `after_create` restores them
        # from, so that changing them can be undone/redone.
        values["headers"] = [
            {"key": header.key, "value": header.value}
            for header in instance.headers.all()
        ]
        values["query_params"] = [
            {"key": query_param.key, "value": query_param.value}
            for query_param in instance.query_params.all()
        ]
        values["form_data"] = [
            {"key": form_data.key, "value": form_data.value}
            for form_data in instance.form_data.all()
        ]
        return values

    def formula_generator(
        self, service: ServiceType
    ) -> Generator[str | Instance, str, None]:
        """Handles related fields"""

        yield from super().formula_generator(service)

        # Return form_data formulas
        for fdata in service.form_data.all():
            new_formula = yield BaserowFormulaObject.to_formula(fdata.value)
            if new_formula is not None:
                fdata.value = new_formula
                yield fdata

        # Return headers formulas
        for header in service.headers.all():
            new_formula = yield BaserowFormulaObject.to_formula(header.value)
            if new_formula is not None:
                header.value = new_formula
                yield header

        # Return headers formulas
        for query_param in service.query_params.all():
            new_formula = yield BaserowFormulaObject.to_formula(query_param.value)
            if new_formula is not None:
                query_param.value = new_formula
                yield query_param

    def serialize_property(
        self,
        service: CoreHTTPRequestService,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        """
        Handles related fields.
        """

        if prop_name == "form_data":
            return [
                {
                    "key": m.key,
                    "value": m.value,
                }
                for m in service.form_data.all()
            ]

        if prop_name == "headers":
            return [
                {
                    "key": m.key,
                    "value": m.value,
                }
                for m in service.headers.all()
            ]

        if prop_name == "query_params":
            return [
                {
                    "key": m.key,
                    "value": m.value,
                }
                for m in service.query_params.all()
            ]

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def create_instance_from_serialized(
        self,
        serialized_values,
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        Responsible for creating related data (headers, query params, form_data).
        """

        # An export that stripped these leaves the keys with a `None` value,
        # so the row is kept and the value comes back as an empty formula for
        # somebody to fill in.
        def rows_of(prop_name):
            return [
                {**row, "value": row.get("value") or {}}
                for row in (serialized_values.pop(prop_name, None) or [])
            ]

        headers = rows_of("headers")
        query_params = rows_of("query_params")
        form_data = rows_of("form_data")

        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        HTTPFormData.objects.bulk_create(
            [
                HTTPFormData(
                    **fdata,
                    service=service,
                )
                for fdata in form_data
            ]
        )

        HTTPHeader.objects.bulk_create(
            [
                HTTPHeader(
                    **header,
                    service=service,
                )
                for header in headers
            ]
        )

        HTTPQueryParam.objects.bulk_create(
            [
                HTTPQueryParam(
                    **query_param,
                    service=service,
                )
                for query_param in query_params
            ]
        )

        return service

    def enhance_queryset(self, queryset):
        return (
            super()
            .enhance_queryset(queryset)
            .prefetch_related("headers", "query_params", "form_data")
        )

    def with_default_integration(
        self, values: Dict[str, Any], user: AbstractUser, application
    ) -> Dict[str, Any]:
        """
        A new request starts without authentication, even when the application
        has an HTTP authentication integration, so a key is never sent
        somewhere nobody chose to send it.
        """

        return values.copy()

    def get_configuration_errors(
        self, service: CoreHTTPRequestService
    ) -> dict[str, str]:
        errors = {}
        has_integration = service.integration_id and service.integration is not None
        # With an HTTP authentication, an empty URL is its base URL.
        if not has_integration and not (service.url or {}).get("formula", "").strip():
            errors["url"] = "required"
        if has_integration:
            integration = service.integration.specific
            if isinstance(integration, HTTPAuthIntegration) and (
                not integration.base_url
                or not integration.key
                or is_unreadable_secret(integration.key)
            ):
                errors["integration_id"] = "invalid"
        return errors

    def max_dispatch_seconds(self, service: CoreHTTPRequestService) -> int:
        # For a click, whose request gets one timeout in all. The watchdog
        # hangs up at the deadline; should the hang-up land late, a read
        # already waiting still stops within `operation_timeout`, the whole
        # timeout at most, so doubling covers it, and an address lookup,
        # which no timeout bounds.
        return (service.timeout or 0) * 2

    def get_schema_name(self, service: CoreHTTPRequestService) -> str:
        return f"HTTPRequest{service.id}Schema"

    def generate_schema(
        self,
        service: CoreHTTPRequestService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Generates the schema for the request response.
        """

        properties = {}

        # A stored failure is a message rather than an answer, so it
        # describes no shape. Without this the body would come back as an
        # empty object.
        sample_data = service.sample_data
        if sample_data and "_error" in sample_data:
            sample_data = None

        if (allowed_fields is None or "body" in allowed_fields) and sample_data:
            schema_builder = SchemaBuilder()
            schema_builder.add_object(sample_data.get("data", {}).get("body", {}))
            schema = schema_builder.to_schema()

            properties |= {
                "body": schema
                | {
                    "title": "Body",
                }
            }

        if allowed_fields is None or "raw_body" in allowed_fields:
            properties.update(
                **{
                    "raw_body": {
                        "type": "string",
                        "title": "Raw body",
                    },
                },
            )

        if allowed_fields is None or "body_omitted" in allowed_fields:
            properties.update(
                **{
                    "body_omitted": {
                        "type": "boolean",
                        "title": "Body omitted",
                        "description": "True when the response was not text (a "
                        "PDF, an image) and its body was not kept.",
                    },
                },
            )

        if allowed_fields is None or "headers" in allowed_fields:
            schema = {}
            if sample_data:
                schema_builder = SchemaBuilder()
                schema_builder.add_object(
                    sample_data.get("data", {}).get("headers", {})
                )
                schema = schema_builder.to_schema()
                for key, property_schema in schema.get("properties", {}).items():
                    if key != key.lower():
                        property_schema["deprecated"] = True
                        property_schema["description"] = (
                            f"Deprecated: use the lowercase `{key.lower()}` key instead."
                        )

            properties.update(
                **{
                    "headers": {
                        "type": "object",
                        "properties": {
                            "Content-Type": {
                                "type": "string",
                                "description": "Deprecated: use the lowercase "
                                "`content-type` key instead.",
                                "deprecated": True,
                            },
                            "content-type": {
                                "type": "string",
                                "description": "The MIME type of the response body",
                            },
                            "Content-Length": {
                                "type": "number",
                                "description": "Deprecated: use the lowercase "
                                "`content-length` key instead.",
                                "deprecated": True,
                            },
                            "content-length": {
                                "type": "number",
                                "description": "The length of the response body in octets (8-bit bytes)",
                            },
                            "ETag": {
                                "type": "string",
                                "description": "Deprecated: use the lowercase `etag` key "
                                "instead.",
                                "deprecated": True,
                            },
                            "etag": {
                                "type": "string",
                                "description": "An identifier for a specific version of "
                                "a resource",
                            },
                        },
                        "title": "Headers",
                    }
                    | schema,
                },
            )

        if allowed_fields is None or "status_code" in allowed_fields:
            properties.update(
                **{
                    "status_code": {
                        "type": "number",
                        "title": "Status code",
                    },
                },
            )

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def formulas_to_resolve(
        self, service: CoreHTTPRequestService
    ) -> list[FormulaToResolve]:
        formulas = [
            FormulaToResolve("url", service.url, ensure_string, 'property "URL"'),
        ]

        # Only what the body type sends is resolved: a body left from another
        # type must neither fail the request nor be checked.
        if service.body_type in (BODY_TYPE.JSON, BODY_TYPE.RAW):
            formulas.insert(
                0,
                FormulaToResolve(
                    "body_content",
                    service.body_content,
                    ensure_string,
                    'property "body_content"',
                ),
            )

        if service.body_type == BODY_TYPE.FORM:
            for fdata in service.form_data.all():
                formulas.append(
                    FormulaToResolve(
                        f"form_data_{fdata.id}",
                        fdata.value,
                        ensure_string,
                        f'form data "{fdata.key}"',
                    ),
                )

        for header in service.headers.all():
            formulas.append(
                FormulaToResolve(
                    f"header_{header.id}",
                    header.value,
                    ensure_string,
                    f'header "{header.key}"',
                ),
            )

        for param in service.query_params.all():
            formulas.append(
                FormulaToResolve(
                    f"param_{param.id}",
                    param.value,
                    ensure_string,
                    f'query parameter "{param.key}"',
                ),
            )

        return formulas

    def _body_has_formula(self, service: CoreHTTPRequestService) -> bool:
        """
        Returns True if the JSON body is built from a formula that interpolates a
        runtime value, e.g. a data source via `get(...)` or a function like `now()`.

        This is used to customize the JSON validation error with a more specific
        error message.
        """

        formula = (service.body_content or {}).get("formula") or ""

        registered_functions = set(formula_runtime_function_registry.get_types())
        return any(
            match.group(1).lower() in registered_functions
            for match in RE_FORMULA_FUNCTION.finditer(formula)
        )

    def _get_http_auth_integration(
        self, service: CoreHTTPRequestService
    ) -> Optional[HTTPAuthIntegration]:
        """
        :return: The HTTP authentication integration of the service, if it has
            one. Whether it may be used from here was already checked by the
            service handler before the dispatch.
        """

        if not service.integration_id:
            return None

        integration = service.integration.specific
        if not isinstance(integration, HTTPAuthIntegration):
            raise ServiceImproperlyConfiguredDispatchException(
                "The integration has the wrong type for this service."
            )
        return integration

    def _authenticate(
        self,
        integration: HTTPAuthIntegration,
        url: str,
        headers: Dict[str, str],
        query_params: Dict[str, str],
    ) -> Tuple[str, Dict[str, str], Dict[str, str]]:
        """
        Joins the URL to the base URL of the integration, and adds its key.

        :raises ServiceImproperlyConfiguredDispatchException: When the key isn't
            set or can't be read, or the URL isn't on the base URL. Nothing is
            sent then.
        """

        if not integration.key or is_unreadable_secret(integration.key):
            raise ServiceImproperlyConfiguredDispatchException(
                "The HTTP authentication has no key. Enter it again in the integration."
            )

        try:
            url = join_url(url, integration.base_url)
        except URLNotOnBaseURL as exc:
            raise ServiceImproperlyConfiguredDispatchException(
                "The URL must be a path, or a full URL on the base URL of the HTTP "
                f"authentication ({integration.base_url}). The request was not sent."
            ) from exc

        return apply_http_auth(integration, url, headers, query_params)

    def _send_request(
        self,
        service: CoreHTTPRequestService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
        http_method: str,
        **body_kwargs,
    ):
        """
        Sends the request with the service's resolved URL, headers and query
        params, and returns the response, its body already read.

        :raises request_exceptions.Timeout: When the service's timeout passes,
            so that each caller decides what a timeout means for it.
        """

        headers = {"user-agent": f"Baserow/{BASEROW_VERSION}/HTTPRequestService"} | {
            h.key: resolved_values[f"header_{h.id}"] for h in service.headers.all()
        }
        query_params = {
            q.key: resolved_values[f"param_{q.id}"] for q in service.query_params.all()
        }
        url = resolved_values["url"]

        auth_kwargs = {}
        integration = self._get_http_auth_integration(service)

        def without_key(message: str) -> str:
            # A failure can quote the URL as sent, a query parameter key in it.
            return message if integration is None else hide_key(message, integration)

        if integration is not None:
            url, headers, query_params = self._authenticate(
                integration, url, headers, query_params
            )
            auth_kwargs = {
                "redirects_stay_on_base_url": integration.base_url,
                # Requests would replace the `Authorization` header with the
                # worker's `.netrc` credentials for a matching host.
                "send_netrc_credentials": False,
            }

        # One deadline for the whole exchange, every redirect and every body
        # included. Requests' own timeout starts again on every hop and every
        # byte, so on its own it does not bound a click, or the lock that
        # guards its row.
        deadline = (
            time.monotonic()
            + service.timeout * dispatch_context.external_request_timeouts
        )
        try:
            return send_http_request(
                method=http_method,
                url=url,
                headers=headers,
                params=query_params,
                deadline=deadline,
                operation_timeout=service.timeout,
                redirects_stay_on_host=dispatch_context.redirects_stay_on_host,
                refuse_private_addresses=dispatch_context.refuse_private_addresses,
                **auth_kwargs,
                **body_kwargs,
            )
        except (
            ServiceImproperlyConfiguredDispatchException,
            RedirectNotAllowedDispatchException,
        ):
            # Too big, or redirected where the caller doesn't follow. The
            # message names no address, so it travels as it is rather than as
            # an unknown error.
            raise
        except UnacceptableAddressException as e:
            # Refused before anything was sent, so a caller counting outbound
            # traffic must not count it.
            raise AddressNotAllowedDispatchException(f"Invalid URL: {url}") from e
        except ConnectionError as e:
            # A lookup, refused or reset connection: transient, so retryable.
            raise RuntimeDispatchException(f"Invalid URL: {url}") from e
        except request_exceptions.Timeout:
            raise
        except request_exceptions.RequestException as e:
            # Dropped connection, broken chunked encoding and the like, which a
            # later attempt may not hit again.
            raise RuntimeDispatchException(without_key(str(e))) from e
        except Exception as e:
            # Not `logger.exception`: loguru prints the frame locals beside the
            # traceback, and this frame holds the URL, every resolved header
            # and the body. Only the class of the failure is logged.
            logger.error(
                "Error while dispatching HTTP request: {exception}. The "
                "failure itself is not logged: it names the address and what "
                "was sent with it.",
                exception=type(e).__name__,
            )
            raise UnexpectedDispatchException(
                f"Unknown error: {without_key(str(e))}"
            ) from e

    def dispatch_data(
        self,
        service: CoreHTTPRequestService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        """
        Sends the request to the endpoint using the given data.
        """

        body_content = resolved_values.get("body_content", "")
        body_dict = {}

        if service.body_type == BODY_TYPE.JSON:  # JSON payload
            try:
                # `strict=False` allows raw control characters (e.g. newlines,
                # tabs, etc) inside JSON string values. This is necessary because
                # the body can be the resolved output of a formula which contains
                # control chars.
                body_dict["json"] = (
                    json.loads(body_content, strict=False) if body_content else None
                )
            except json.JSONDecodeError as e:
                message = "The body is not a valid JSON"
                if self._body_has_formula(service):
                    message += (
                        ". If the body includes a value from a formula, wrap "
                        "it with to_json() so it is correctly quoted and "
                        "escaped, e.g. concat('{\"value\": ', to_json(get('...')), '}')."
                    )
                raise ServiceImproperlyConfiguredDispatchException(message) from e
        elif service.body_type == BODY_TYPE.FORM:  # Form multipart payload
            body_dict["data"] = {
                f.key: resolved_values[f"form_data_{f.id}"]
                for f in service.form_data.all()
            }
        elif service.body_type == BODY_TYPE.RAW:  # Raw payload
            body_dict["data"] = body_content

        try:
            response = self._send_request(
                service,
                resolved_values,
                dispatch_context,
                service.http_method,
                **body_dict,
            )
        except request_exceptions.Timeout:
            return {
                "data": {
                    "raw_body": "",
                    "body": "",
                    "body_omitted": False,
                    "headers": {},
                    "status_code": 504,
                    # Not an answer of the server: this side stopped waiting.
                    "timed_out": True,
                }
            }

        # Preserve the original keys for existing formulas and add normalized
        # aliases so new formulas don't depend on the server's casing.
        response_headers = dict(response.headers.items())
        for key, value in tuple(response_headers.items()):
            response_headers.setdefault(key.lower(), value)

        body_omitted = not is_text_media_type(response_headers.get("content-type"))
        if not body_omitted:
            try:
                # Try to parse as JSON whatever the text media type says. A
                # misconfigured API may return JSON as `text/html`, or without
                # a content-type at all.
                response_body = response.json()
            except request_exceptions.JSONDecodeError:
                # Otherwise, fall back to text
                response_body = response.text

            # A JSON body can carry a NUL character as `\u0000`, a text body as
            # a raw byte. PostgreSQL refuses a NUL in json and text columns,
            # and the body lands in several: the node result, the sample data
            # of a test run, and any row a later node writes it into. Remove
            # them once, here.
            response_body = remove_null_characters(response_body)
        else:
            # A body that isn't text (a PDF, an image, an archive) is of no use
            # to a later node, and decoding it would store garbage in every
            # node result and in the sample data of a test run. The status code
            # and the headers still say what came back, and `body_omitted`
            # lets a workflow tell an empty answer from a discarded one.
            response_body = ""

        data = {
            "raw_body": ensure_string(response_body, allow_empty=True),
            "body": response_body,
            "body_omitted": body_omitted,
            "headers": response_headers,
            "status_code": response.status_code,
        }

        return {"data": data}

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(data=data["data"])


class CoreHTTPDataSourceServiceType(ListServiceTypeMixin, CoreHTTPRequestServiceType):
    """
    An HTTP request used as a data source. It always sends a GET without a
    body. Its result is the parsed JSON body of the response, or, when the service
    returns a list, the records of the list found at `list_path` in it.
    """

    type = "http_get"
    model_class = CoreHTTPDataSourceService
    dispatch_types = [DispatchTypes.DATA]

    # The URL stays for the same reason as on the action.
    sensitive_fields = ["headers", "query_params"]

    allowed_fields = ["integration_id", "url", "timeout", "returns_list", "list_path"]

    _serializer_field_names = [
        "integration_id",
        "url",
        "headers",
        "query_params",
        "timeout",
        "returns_list",
        "list_path",
    ]

    request_serializer_field_names = [
        "integration_id",
        "url",
        "headers",
        "query_params",
        "timeout",
        "returns_list",
        "list_path",
    ]

    # A published page reads the records differently when they're a list.
    public_serializer_field_names = ["returns_list"]

    class SerializedDict(ServiceDict):
        url: str
        headers: List[Dict[str, str]]
        query_params: List[Dict[str, str]]
        timeout: int
        returns_list: bool
        list_path: str

    # The property holding a record's position in the list, for records which
    # don't all have an `id` of their own.
    position_id_property = "_id"

    simple_formula_fields = ["url"]

    @property
    def serializer_field_overrides(self):
        overrides = super().serializer_field_overrides
        return {
            "integration_id": overrides["integration_id"],
            "url": overrides["url"],
            "headers": overrides["headers"],
            "query_params": overrides["query_params"],
            # The model's default is the action's, which Django doesn't let a
            # child model override.
            "timeout": serializers.IntegerField(
                required=False,
                min_value=1,
                max_value=HTTP_DATA_SOURCE_TIMEOUT_MAX,
                default=HTTP_DATA_SOURCE_TIMEOUT_DEFAULT,
                help_text=CoreHTTPRequestService._meta.get_field("timeout").help_text,
            ),
            "returns_list": serializers.BooleanField(
                required=False,
                default=False,
                help_text=CoreHTTPDataSourceService._meta.get_field(
                    "returns_list"
                ).help_text,
            ),
            "list_path": serializers.CharField(
                required=False,
                allow_blank=True,
                max_length=255,
                help_text=CoreHTTPDataSourceService._meta.get_field(
                    "list_path"
                ).help_text,
            ),
        }

    def returns_list(self, service: CoreHTTPDataSourceService) -> bool:
        return service.returns_list

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[CoreHTTPDataSourceService] = None,
    ) -> Dict[str, Any]:
        # A new service, or one replacing a service of another type, starts with
        # the data source timeout rather than the model's.
        if "timeout" not in values and (
            instance is None or type(instance) is not self.model_class
        ):
            values = {**values, "timeout": HTTP_DATA_SOURCE_TIMEOUT_DEFAULT}

        return super().prepare_values(values, user, instance)

    def after_update(
        self,
        instance: CoreHTTPDataSourceService,
        values: Dict,
        changes: Dict[str, Tuple],
    ):
        super().after_update(instance, values, changes)

        # The sample data was made for the previous shape or list path. It's made
        # again from the response kept with it, or the data source has to be
        # tested again when there's none.
        if "returns_list" in changes or (
            "list_path" in changes and instance.returns_list
        ):
            returned_list = changes.get("returns_list", (instance.returns_list,))[0]
            tested = self.get_tested_response(instance, returned_list)
            instance.sample_data = (
                self._sample_data_from_response(
                    instance, tested["response"], instance.sample_data
                )
                if tested
                else None
            )
            instance.save(update_fields=["sample_data"])

    def get_tested_response(
        self, service: CoreHTTPDataSourceService, returned_list: bool
    ) -> Optional[Dict[str, Any]]:
        """
        Returns the response the last test of the service stored, as
        `{"response": ...}` since a response can be null, or None when there is
        none.

        :param service: The service whose sample data holds the response.
        :param returned_list: Whether the service returned a list when it was
            tested: the response is then kept next to the records read from it.
        """

        sample_data = self.get_sample_data(service, None)
        if not sample_data or "data" not in sample_data:
            return None
        data = sample_data["data"]
        if not returned_list:
            return {"response": data}
        if not isinstance(data, dict) or "response" not in data:
            return None
        return {"response": data["response"]}

    def _sample_data_from_response(
        self,
        service: CoreHTTPDataSourceService,
        response: Any,
        tested_sample_data: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Returns the sample data a test of the service would have stored for the
        response, or None when the response doesn't fit the service.
        """

        if not service.returns_list:
            return {**tested_sample_data, "data": response}

        try:
            records = self._to_records(self._get_list(response, service.list_path))
        except ServiceImproperlyConfiguredDispatchException:
            return None

        count = self.get_default_result_limit(service)
        return {
            **tested_sample_data,
            "data": {
                "results": records[:count],
                "has_next_page": len(records) > count,
                "response": self._sample_response(response),
            },
        }

    def get_schema_name(self, service: CoreHTTPDataSourceService) -> str:
        return f"HTTPDataSource{service.id}Schema"

    def _sample_data_schema(
        self, service: CoreHTTPDataSourceService
    ) -> Optional[Dict[str, Any]]:
        """
        Builds a schema from the response the last test stored, or returns None
        when there is no usable one.
        """

        sample_data = self.get_sample_data(service, None)
        if not sample_data or "data" not in sample_data:
            return None

        schema_builder = SchemaBuilder()
        schema_builder.add_object(sample_data["data"])
        schema = schema_builder.to_schema()
        schema.pop("$schema", None)
        return self._with_titles(schema)

    def _with_titles(self, schema: Dict[str, Any]) -> Dict[str, Any]:
        """
        Gives each property of the schema its key as a title, which is what the
        editor shows to choose it.
        """

        if "properties" in schema:
            schema["properties"] = {
                key: {**self._with_titles(value), "title": key}
                for key, value in schema["properties"].items()
            }
        if isinstance(schema.get("items"), dict):
            schema["items"] = self._with_titles(schema["items"])
        return schema

    def _filter_properties(
        self, schema: Dict[str, Any], allowed_fields: Optional[List[str]]
    ) -> Dict[str, Any]:
        if allowed_fields is None or "properties" not in schema:
            return schema

        paths = [self._to_used_path(name) for name in allowed_fields]
        if any(not path for path in paths):
            # The whole value is used.
            return schema

        allowed = {path[0] for path in paths}
        return {
            **schema,
            "properties": {
                key: value
                for key, value in schema["properties"].items()
                if key in allowed
            },
        }

    def generate_schema(
        self,
        service: CoreHTTPDataSourceService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if service.returns_list:
            return self._list_schema(service, allowed_fields)

        schema = self._sample_data_schema(service)
        if schema is None:
            return None

        return {
            **self._filter_properties(schema, allowed_fields),
            "title": self.get_schema_name(service),
        }

    def _list_schema(
        self,
        service: CoreHTTPDataSourceService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        sample_data = self.get_sample_data(service, None)
        if not sample_data or "results" not in (sample_data.get("data") or {}):
            return None

        schema_builder = SchemaBuilder()
        schema_builder.add_object(sample_data["data"]["results"])
        schema = self._with_titles(schema_builder.to_schema())
        schema.pop("$schema", None)

        if "items" not in schema:
            # An empty list says nothing about its records.
            return None

        return {
            **schema,
            "items": self._filter_properties(schema["items"], allowed_fields),
            "title": self.get_schema_name(service),
        }

    def formulas_to_resolve(
        self, service: CoreHTTPDataSourceService
    ) -> list[FormulaToResolve]:
        formulas = [
            FormulaToResolve("url", service.url, ensure_string, 'property "URL"'),
        ]

        for header in service.headers.all():
            formulas.append(
                FormulaToResolve(
                    f"header_{header.id}",
                    header.value,
                    ensure_string,
                    f'header "{header.key}"',
                ),
            )

        for param in service.query_params.all():
            formulas.append(
                FormulaToResolve(
                    f"param_{param.id}",
                    param.value,
                    ensure_string,
                    f'query parameter "{param.key}"',
                ),
            )

        return formulas

    def _fetch_body(
        self,
        service: CoreHTTPDataSourceService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        """
        Sends the GET request and returns its parsed JSON body.

        :raises RuntimeDispatchException: When the request timed out.
        :raises RemoteBusyDispatchException: When the server answered with a 5xx
            or a 429, which a later attempt may not get.
        :raises RemoteRefusedDispatchException: When the server answered with
            any other status outside 2xx, or with a body that isn't JSON.
        """

        # With an HTTP authentication, an empty URL is its base URL.
        if not resolved_values["url"] and not service.integration_id:
            raise ServiceImproperlyConfiguredDispatchException("The URL is missing.")

        # A data source's errors reach the visitors of a published page, so
        # unlike the action's they name neither the address nor what the
        # request library said about it: either can carry the query string,
        # and the credential in it.
        try:
            response = self._send_request(
                service, resolved_values, dispatch_context, HTTP_METHOD.GET
            )
        except request_exceptions.Timeout as e:
            raise RuntimeDispatchException(
                f"The request timed out after {service.timeout} seconds."
            ) from e
        except AddressNotAllowedDispatchException as e:
            raise AddressNotAllowedDispatchException(
                "The address of the request is not allowed."
            ) from e
        except RuntimeDispatchException as e:
            raise RuntimeDispatchException(
                f"The server could not be reached: {type(e.__cause__).__name__}."
            ) from e
        except UnexpectedDispatchException as e:
            raise UnexpectedDispatchException(
                f"The request could not be sent: {type(e.__cause__).__name__}."
            ) from e

        status_code = response.status_code
        if status_code == 429 or status_code >= 500:
            raise RemoteBusyDispatchException(
                f"The server answered with status {status_code}."
            )
        if not 200 <= status_code < 300:
            raise RemoteRefusedDispatchException(
                f"The server answered with status {status_code}."
            )

        try:
            body = response.json()
        except (ValueError, UnicodeDecodeError) as e:
            # `requests`' JSONDecodeError is a ValueError.
            raise RemoteRefusedDispatchException(
                "The response is not valid JSON."
            ) from e

        # PostgreSQL refuses a NUL character in the json column the sample data
        # is stored in.
        return remove_null_characters(body)

    def dispatch_data(
        self,
        service: CoreHTTPDataSourceService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        body = self._fetch_body(service, resolved_values, dispatch_context)
        if not service.returns_list:
            return body

        # A test stores the result as the sample data, which then also keeps the
        # response the records were read from, to choose another list in it.
        is_test = dispatch_context.use_sample_data and (
            dispatch_context.update_sample_data_for is None
            or service in dispatch_context.update_sample_data_for
        )

        try:
            records = self._to_records(self._get_list(body, service.list_path))
        except ServiceImproperlyConfiguredDispatchException as e:
            if not is_test:
                raise
            # The response has changed since the list was chosen in it. The test
            # keeps the new response, with why it has no records, so the
            # records can be chosen in it again.
            return {
                "results": [],
                "has_next_page": False,
                "response": self._sample_response(body),
                "error": str(e),
            }

        if (
            dispatch_context.only_record_id is not None
            and dispatch_context.is_adhoc_refinable(service)
        ):
            wanted = str(dispatch_context.only_record_id)
            records = [
                record for record in records if str(self._record_id(record)) == wanted
            ]

        offset, count = dispatch_context.range(service)
        if count is None:
            count = self.get_default_result_limit(service)
        count = min(count, self.get_max_result_limit(service))

        data = {
            "results": records[offset : offset + count],
            "has_next_page": len(records) > offset + count,
        }
        if is_test:
            data["response"] = self._sample_response(body)
        return data

    def dispatch_transform(self, data: Any) -> DispatchResult:
        return DispatchResult(data=data)

    def extract_properties(
        self, service: CoreHTTPDataSourceService, path: List[str], **kwargs
    ) -> List[str]:
        # The values of a response nest, so the whole path a page uses is kept:
        # showing `user.name` must not make the rest of the user public. The
        # path is stored as JSON, as a key of the response can have a dot.
        return [json.dumps([str(part) for part in path])]

    def extract_collection_properties(
        self, service: CoreHTTPDataSourceService, schema_property: str
    ) -> List[str]:
        # The formulas of the collection's elements say which values of its
        # items they show. Of the items themselves, only what identifies them is
        # needed, not the whole list.
        return self.extract_properties(service, [schema_property, "*", "id"])

    def _to_used_path(self, property_name: str) -> List[str]:
        """
        Returns the path of a property a page uses. Elements also add property
        names of their own, such as the property a repeat iterates over, which
        are the path of a single key.
        """

        try:
            path = json.loads(property_name)
        except (TypeError, ValueError):
            path = None
        if isinstance(path, list) and all(isinstance(part, str) for part in path):
            return path
        return [str(property_name)]

    def _keep_used(self, value: Any, paths: List[List[str]]) -> Any:
        """
        Returns the parts of the value the paths lead to. An item of a list
        which no path leads to becomes None, so that the others keep their
        index.

        In a list, `*` leads to every item, an index to one, and any other key
        to that key in every item: the way the records of a repeat over the
        list are read.
        """

        if any(not path for path in paths):
            return value

        if isinstance(value, dict):
            kept = {}
            for key, item in value.items():
                rests = [path[1:] for path in paths if path[0] in (key, "*")]
                if rests:
                    kept[key] = self._keep_used(item, rests)
            return kept

        if isinstance(value, list):
            kept = []
            for index, item in enumerate(value):
                rests = [
                    path[1:] if path[0] in ("*", str(index)) else path
                    for path in paths
                    if path[0] in ("*", str(index)) or not path[0].isdigit()
                ]
                kept.append(self._keep_used(item, rests) if rests else None)
            return kept

        # A single value has none of the properties the paths lead to.
        return None

    def sanitize_result(self, service, result, allowed_field_names):
        paths = [self._to_used_path(name) for name in allowed_field_names]
        if not service.returns_list:
            return self._keep_used(result, paths)

        if result is None:
            return None

        # The position is what tells records apart when they have no `id`.
        paths.append([self.position_id_property])
        return {
            **result,
            "results": [self._keep_used(record, paths) for record in result["results"]],
        }

    def prepare_record_ids(self, record_ids: List[Any]) -> List[Any]:
        # An API's ids can be strings as much as numbers.
        return [
            record_id if isinstance(record_id, int) else str(record_id)
            for record_id in record_ids
            if record_id not in ("", None)
        ]

    def get_max_result_limit(self, service: CoreHTTPDataSourceService):
        return HTTP_DATA_SOURCE_MAX_RESULT_LIMIT

    def get_default_result_limit(self, service: CoreHTTPDataSourceService):
        return HTTP_DATA_SOURCE_DEFAULT_RESULT_LIMIT

    def _get_list(self, body: Any, list_path: str) -> List[Any]:
        """
        Returns the list at the dotted `list_path` of the body, the body itself
        when the path is blank.
        """

        value = body
        list_path = (list_path or "").strip()
        for part in list_path.split(".") if list_path else []:
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                raise ServiceImproperlyConfiguredDispatchException(
                    f'The path "{list_path}" was not found in the response.'
                )

        if not isinstance(value, list):
            where = f'at "{list_path}"' if list_path else "as the response"
            raise ServiceImproperlyConfiguredDispatchException(
                f"Expected a list {where}, got {type(value).__name__}."
            )

        return value

    def _to_records(self, items: List[Any]) -> List[Dict[str, Any]]:
        """
        Makes a record of each item. An item that isn't an object becomes one
        with a `value`. When not every record has an `id`, each gets its position
        as `_id` instead.
        """

        records = [
            item if isinstance(item, dict) else {"value": item} for item in items
        ]

        if all(record.get("id") is not None for record in records):
            return records

        return [
            {**record, self.position_id_property: index}
            for index, record in enumerate(records)
        ]

    def _record_id(self, record: Dict[str, Any]) -> Any:
        """
        Returns what identifies the record, the way the frontend reads it: its
        position when it was given one, so that in a list of records with and
        without an `id` a position never matches another record's `id`.
        """

        position = record.get(self.position_id_property)
        return position if position is not None else record.get("id")

    def _sample_response(self, value: Any) -> Any:
        """
        Returns the response with only the first items of each of its lists:
        what the form needs to show its shape and choose the list in it.
        """

        if isinstance(value, dict):
            return {key: self._sample_response(item) for key, item in value.items()}
        if isinstance(value, list):
            return [
                self._sample_response(item)
                for item in value[:HTTP_DATA_SOURCE_SAMPLE_RESPONSE_LIST_LENGTH]
            ]
        return value


class CoreSMTPEmailServiceType(CoreServiceType):
    type = "smtp_email"
    model_class = CoreSMTPEmailService
    dispatch_types = [DispatchTypes.ACTION]
    is_external = True
    integration_type = SMTPIntegrationType.type

    allowed_fields = [
        "integration_id",
        "use_instance_smtp_settings",
        "from_email",
        "from_name",
        "to_emails",
        "cc_emails",
        "bcc_emails",
        "subject",
        "body_type",
        "body",
    ]

    # Who the message goes to and what it says. A literal recipient is somebody
    # personal data, and a literal body is whatever the button was set up to
    # send, so neither travels to a third party the way the configuration does.
    sensitive_fields = [
        "from_email",
        "from_name",
        "to_emails",
        "cc_emails",
        "bcc_emails",
        "subject",
        "body",
    ]

    serializer_field_names = [
        "integration_id",
        "use_instance_smtp_settings",
        "instance_smtp_settings_enabled",
        "from_email",
        "from_name",
        "to_emails",
        "cc_emails",
        "bcc_emails",
        "subject",
        "body_type",
        "body",
    ]

    class SerializedDict(ServiceDict):
        use_instance_smtp_settings: bool
        from_email: str
        from_name: str
        to_emails: str
        cc_emails: str
        bcc_emails: str
        subject: str
        body_type: str
        body: str

    simple_formula_fields = [
        "from_email",
        "from_name",
        "to_emails",
        "cc_emails",
        "bcc_emails",
        "subject",
        "body",
    ]

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "use_instance_smtp_settings": serializers.BooleanField(
                required=False,
                default=self.instance_smtp_is_available(),
                help_text=CoreSMTPEmailService._meta.get_field(
                    "use_instance_smtp_settings"
                ).help_text,
            ),
            "integration_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The id of the SMTP integration.",
            ),
            "instance_smtp_settings_enabled": serializers.ReadOnlyField(
                help_text="Whether the instance SMTP configuration can be used and should be the default option in the UI.",
            ),
            "from_email": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("from_email").help_text,
            ),
            "from_name": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("from_name").help_text,
            ),
            "to_emails": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("to_emails").help_text,
            ),
            "cc_emails": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("cc_emails").help_text,
            ),
            "bcc_emails": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("bcc_emails").help_text,
            ),
            "subject": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("subject").help_text,
            ),
            "body_type": serializers.ChoiceField(
                choices=[
                    ("plain", "Plain Text"),
                    ("html", "HTML"),
                ],
                help_text=CoreSMTPEmailService._meta.get_field("body_type").help_text,
                required=False,
                default="plain",
            ),
            "body": FormulaSerializerField(
                help_text=CoreSMTPEmailService._meta.get_field("body").help_text,
            ),
        }

    # Why this installation cannot send through its own server. Returned as a
    # code rather than a sentence, so each caller can word it for its own
    # reader and translate it.
    INSTANCE_SMTP_TURNED_OFF = "turned_off"
    INSTANCE_SMTP_NO_SERVER = "no_server"

    def instance_smtp_is_available(self) -> bool:
        """
        Whether a service may send through this installation's own mail
        server. The setting and a host are what the Application Builder and
        automations have always gone by; what the backend does with a message
        is left to callers that must know it is delivered, see
        `instance_smtp_unavailable_reason`.

        :return: True when the instance server may be used.
        """

        return bool(
            settings.INTEGRATION_ALLOW_SMTP_SERVICE_TO_USE_INSTANCE_SETTINGS
            and getattr(settings, "EMAIL_HOST", "")
        )

    def instance_smtp_unavailable_reason(self) -> Optional[str]:
        """
        Why a message handed to this installation's own server would not be
        delivered. Stricter than `instance_smtp_is_available`: a backend that
        only prints the message counts as having no server. For a caller with
        no integration to fall back on, such as a button field's action.

        :return: One of the `INSTANCE_SMTP_*` codes, or `None` when it can.
        """

        if not settings.INTEGRATION_ALLOW_SMTP_SERVICE_TO_USE_INSTANCE_SETTINGS:
            return self.INSTANCE_SMTP_TURNED_OFF

        # The same question a dispatch asks, so the editor cannot offer an
        # action that the send then refuses for want of a host.
        if not self.instance_smtp_is_available():
            return self.INSTANCE_SMTP_NO_SERVER

        if not can_deliver_emails():
            return self.INSTANCE_SMTP_NO_SERVER
        return None

    def _should_use_instance_smtp(self, service: CoreSMTPEmailService) -> bool:
        return bool(
            service.use_instance_smtp_settings and self.instance_smtp_is_available()
        )

    def requires_integration(self, service: CoreSMTPEmailService) -> bool:
        return not self._should_use_instance_smtp(service)

    def get_configuration_errors(self, service: CoreSMTPEmailService) -> dict[str, str]:
        errors = {}
        required = ["to_emails"]
        if service.use_instance_smtp_settings:
            if self.instance_smtp_unavailable_reason():
                errors["use_instance_smtp_settings"] = "unavailable"
        else:
            required.append("from_email")
            if service.integration_id and service.integration is not None:
                integration = service.integration.specific
                if isinstance(integration, SMTPIntegration):
                    if not integration.host or not 1 <= integration.port <= 65535:
                        errors["integration_id"] = "invalid"
                    if integration.use_tls and integration.use_ssl:
                        errors["integration_id"] = "invalid"
        for field in required:
            if not getattr(service, field)["formula"].strip():
                errors[field] = "required"
        return errors

    def prepare_values(self, values, user: AbstractUser, instance=None):
        values = super().prepare_values(values, user, instance)

        use_instance_smtp_settings = (
            values.get(
                "use_instance_smtp_settings",
                instance.use_instance_smtp_settings if instance else True,
            )
            if self.instance_smtp_is_available()
            else False
        )

        if use_instance_smtp_settings:
            values["integration"] = None

        values["use_instance_smtp_settings"] = use_instance_smtp_settings

        return values

    # The timeout is per socket operation rather than for the send as a whole,
    # and a send is a conversation: connect, greeting, EHLO, STARTTLS, EHLO
    # again, AUTH, MAIL FROM, one RCPT per recipient, DATA, the body, QUIT.
    # Sized for a handful of recipients on a relay that is slow at every step.
    SMTP_SEND_SOCKET_OPERATIONS = 15

    def max_dispatch_seconds(self, service: CoreSMTPEmailService) -> int:
        return SMTP_EMAIL_TIMEOUT * self.SMTP_SEND_SOCKET_OPERATIONS

    def get_schema_name(self, service: CoreSMTPEmailService) -> str:
        return f"SMTPEmail{service.id}Schema"

    def generate_schema(
        self,
        service: CoreSMTPEmailService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        properties = {}

        if allowed_fields is None or "success" in allowed_fields:
            properties.update(
                **{
                    "success": {
                        "type": "boolean",
                        "title": "Success",
                        "description": "Whether the email was sent successfully",
                    },
                },
            )

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def formulas_to_resolve(
        self, service: CoreSMTPEmailService
    ) -> list[FormulaToResolve]:
        """
        Returns the formula to resolve for this service.
        """

        ensurers = {
            "to_emails": lambda v: [ensure_email(e) for e in ensure_array(v)],
            "cc_emails": lambda v: [ensure_email(e) for e in ensure_array(v)],
            "bcc_emails": lambda v: [ensure_email(e) for e in ensure_array(v)],
            "subject": ensure_string,
            "body": ensure_string,
        }

        if not self._should_use_instance_smtp(service):
            ensurers = {
                "from_email": ensure_email,
                "from_name": ensure_string,
                **ensurers,
            }

        formulas = []

        for key, ensurer in ensurers.items():
            formulas.append(
                FormulaToResolve(
                    key, getattr(service, key), ensurer, f'property "{key}"'
                )
            )

        return formulas

    def dispatch_data(
        self,
        service: CoreSMTPEmailService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        if not resolved_values["to_emails"]:
            raise InvalidContextContentDispatchException(
                "At least one recipient email is required"
            )

        to_emails = resolved_values["to_emails"]
        cc_emails = resolved_values["cc_emails"]
        bcc_emails = resolved_values["bcc_emails"]

        using_instance_smtp = self._should_use_instance_smtp(service)

        if using_instance_smtp:
            from_email = settings.FROM_EMAIL
            connection = get_connection(
                backend=settings.CELERY_EMAIL_BACKEND,
                timeout=SMTP_EMAIL_TIMEOUT,
            )
            smtp_host = settings.EMAIL_HOST
            smtp_port = settings.EMAIL_PORT
        else:
            if not service.integration_id:
                # This situation can happen if we have changed the
                # configuration variable in the meantime.
                raise ServiceImproperlyConfiguredDispatchException(
                    "Integration for this service is missing"
                )

            smtp_integration = service.integration.specific
            from_email = (
                f"{resolved_values['from_name']} <{resolved_values['from_email']}>"
                if resolved_values["from_name"]
                else resolved_values["from_email"]
            )
            connection = get_connection(
                backend="django.core.mail.backends.smtp.EmailBackend",
                host=smtp_integration.host,
                port=smtp_integration.port,
                # Django's backend replaces a None username or password with the
                # instance's EMAIL_HOST_USER / EMAIL_HOST_PASSWORD, which would
                # authenticate to a host the builder chose.
                username=smtp_integration.username or "",
                password=smtp_integration.password or "",
                use_tls=smtp_integration.use_tls,
                use_ssl=smtp_integration.use_ssl,
                timeout=SMTP_EMAIL_TIMEOUT,
            )
            smtp_host = smtp_integration.host
            smtp_port = smtp_integration.port

        subject = resolved_values["subject"]

        body_content = resolved_values["body"]

        email = EmailMultiAlternatives(
            subject,
            body_content,
            from_email,
            to_emails,
            bcc=bcc_emails,
            cc=cc_emails,
            connection=connection,
        )

        email.content_subtype = service.body_type

        try:
            result = email.send()
            return {
                "data": {
                    "success": result,
                }
            }
        except SMTPNotSupportedError as e:
            # The server was reached and answered, so the click is charged for
            # it even though the fix is in the configuration.
            raise RemoteRefusedDispatchException("TLS not supported by server") from e
        except socket.gaierror as e:
            raise UnreachableAddressDispatchException(
                f"The host {smtp_host}:{smtp_port} could not be reached"
            ) from e
        except ConnectionRefusedError as e:
            raise UnreachableAddressDispatchException(
                f"Connection refused by {smtp_host}:{smtp_port}"
            ) from e
        except SMTPAuthenticationError as e:
            raise RemoteRefusedDispatchException(
                "The username or password is incorrect"
            ) from e
        except SMTPConnectError as e:
            # The server answered the connection with a refusal greeting,
            # typically because it is restarting or overloaded.
            raise RuntimeDispatchException(
                "Unable to connect to the SMTP server"
            ) from e
        except (SMTPServerDisconnected, TimeoutError) as e:
            raise RuntimeDispatchException("The SMTP server did not answer") from e
        except Exception as e:
            raise UnexpectedDispatchException(f"Failed to send email: {str(e)}") from e

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(data=data["data"])

    def export_prepared_values(self, instance: Service) -> dict[str, Any]:
        values = super().export_prepared_values(instance)

        values["integration_id"] = None

        if values.get("integration"):
            del values["integration"]
            values["integration_id"] = instance.integration_id

        return values


class CoreRouterServiceType(CoreServiceType):
    type = "router"
    model_class = CoreRouterService
    allowed_fields = ["default_edge_label"]
    dispatch_types = [DispatchTypes.ACTION]
    serializer_field_names = ["default_edge_label", "edges"]

    class SerializedDict(ServiceDict):
        edges: List[Dict]
        default_edge_label: str

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).prefetch_related("edges")

    @property
    def serializer_field_overrides(self):
        from baserow.contrib.integrations.api.core.serializers import (
            CoreRouterServiceEdgeSerializer,
        )

        return {
            **super().serializer_field_overrides,
            "edges": CoreRouterServiceEdgeSerializer(
                many=True,
                required=False,
                help_text="The edges associated with this service.",
            ),
        }

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Dict[str, str]],
        **kwargs,
    ):
        """
        Responsible for importing the router service and its edges.

        For each edge that we find, generate a new unique ID and store it in the
        `id_mapping` dictionary under the key "automation_edge_outputs".
        """

        for edge in serialized_values["edges"]:
            id_mapping["automation_edge_outputs"][edge["uid"]] = str(uuid.uuid4())

        return super().import_serialized(
            parent,
            serialized_values,
            id_mapping,
            **kwargs,
        )

    def create_instance_from_serialized(
        self,
        serialized_values,
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        Responsible for creating the router service and its edges.
        """

        edges = serialized_values.pop("edges", [])
        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )
        CoreRouterServiceEdge.objects.bulk_create(
            [
                CoreRouterServiceEdge(
                    service=service,
                    label=edge["label"],
                    condition=edge["condition"],
                    uid=id_mapping["automation_edge_outputs"][edge["uid"]],
                )
                for edge in edges
            ]
        )
        return service

    def serialize_property(
        self,
        service: CoreRouterService,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        """
        Responsible for serializing the `edges` properties.

        :param service: The CoreRouterService service.
        :param prop_name: The property name we're serializing.
        :param files_zip: The zip file containing the files.
        :param storage: The storage to use for the files.
        :param cache: The cache to use for the files.
        """

        if prop_name == "edges":
            return [
                {
                    "label": e.label,
                    "uid": str(e.uid),
                    "condition": e.condition,
                }
                for e in service.edges.all()
            ]

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def formulas_to_resolve(self, service: CoreRouterService) -> list[FormulaToResolve]:
        """
        Returns the formula to resolve for this service.
        """

        return [
            FormulaToResolve(
                f"edge_{edge.uid}",
                edge.condition,
                lambda x: ensure_boolean(x, False),
                f'edge "{edge.label}" condition',
            )
            for edge in service.edges.all()
        ]

    def formula_generator(
        self, service: CoreRouterService
    ) -> Generator[str | Instance, str, None]:
        yield from super().formula_generator(service)

        for edge in service.edges.all():
            new_formula = yield edge.condition
            if new_formula is not None:
                edge.condition = new_formula
                yield edge

    def after_update(
        self,
        instance: CoreRouterService,
        values: Dict,
        changes: Dict[str, Tuple],
    ) -> None:
        """
        Responsible for updating router edges which have been PATCHED.

        :param instance: The service we want to manage edges for.
        :param values: A dictionary which may contain edges.
        :param changes: A dictionary containing all changes which were made to the
            service prior to `after_update` being called.
        """

        super().after_update(instance, values, changes)

        if "edges" in values:
            instance.edges.all().delete()
            CoreRouterServiceEdge.objects.bulk_create(
                [
                    CoreRouterServiceEdge(**edge, service=instance, order=index)
                    for index, edge in enumerate(values["edges"])
                ]
            )

    def get_schema_name(self, service: CoreRouterService) -> str:
        return f"CoreRouter{service.id}Schema"

    def export_prepared_values(self, instance: Service) -> dict[str, Any]:
        values = super().export_prepared_values(instance)
        values["edges"] = [
            {
                "label": edge.label,
                "condition": edge.condition,
                "uid": str(edge.uid),
            }
            for edge in instance.edges.all()
        ]
        return values

    def generate_schema(
        self,
        service: CoreRouterService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Generates the schema for the router service.

        :param service: The CoreRouterService instance to generate the schema for.
        :param allowed_fields: Optional list of fields to include in the schema.
        :return: A dictionary representing the schema.
        """

        properties = {}
        if allowed_fields is None or "edge" in allowed_fields:
            properties.update(
                **{
                    "edge": {
                        "title": _("Branch taken"),
                        "type": "object",
                        "properties": {
                            "label": {
                                "type": "string",
                                "title": _("Label"),
                                "description": _(
                                    "The label of the "
                                    "branch that matched the condition."
                                ),
                            },
                        },
                    }
                },
            )

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def dispatch_data(
        self,
        service: CoreRouterService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Dispatches the router service by evaluating the conditions of its edges
        and returning the first edge that matches the condition.

        If no conditions evaluate to true, it returns the last edge by default, which
        is always false.

        :param service: The CoreRouterService instance to dispatch.
        :param resolved_values: The resolved values from the service's formulas.
        :param dispatch_context: The context in which the service is being dispatched.
        :return: A dictionary containing the data of the first matching edge.
        """

        for edge in service.edges.all():
            condition_result = resolved_values[f"edge_{edge.uid}"]
            if condition_result:
                return {
                    "output_uid": str(edge.uid),
                    "data": {"edge": {"label": edge.label}},
                }

        return {
            "output_uid": "",
            "data": {"edge": {"label": service.default_edge_label}},
        }

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(output_uid=data["output_uid"], data=data["data"])

    def get_sample_data(self, service, dispatch_context):
        """
        If a specific output is forced it means that we need to simulate that
        we traversed this specific output. Let's return the related result.
        """

        if (
            dispatch_context.force_outputs is not None
            and service.id in dispatch_context.force_outputs
        ):
            if dispatch_context.force_outputs[service.id]:
                edge = service.edges.get(uid=dispatch_context.force_outputs[service.id])
                return {
                    "output_uid": str(edge.uid),
                    "data": {"edge": {"label": edge.label}},
                }
            else:
                return {
                    "output_uid": "",
                    "data": {"edge": {"label": service.default_edge_label}},
                }

        return super().get_sample_data(service, dispatch_context)

    def get_edges(self, service: Service) -> Dict[str, Dict[str, str]]:
        return {str(e.uid): {"label": e.label} for e in service.edges.all()} | {
            "": {"label": service.default_edge_label}
        }


class CoreGotoServiceType(CoreServiceType):
    type = "goto"
    model_class = CoreGotoService
    allowed_fields = ["condition", "destination_service_id"]
    dispatch_types = [DispatchTypes.ACTION]
    serializer_field_names = ["condition", "destination_service_id"]
    simple_formula_fields = ["condition"]

    class SerializedDict(ServiceDict):
        condition: str
        destination_service_id: int

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "condition": FormulaSerializerField(
                help_text=CoreGotoService._meta.get_field("condition").help_text,
                required=False,
                default="",
            ),
            "destination_service_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text=CoreGotoService._meta.get_field(
                    "destination_service"
                ).help_text,
            ),
        }

    def create_instance_from_serialized(
        self,
        serialized_values,
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        The destination is a reference to another service which may not have
        been imported yet, as the import order is not guaranteed to follow the
        graph order. We therefore null it on this first pass and remap it
        during the second pass in after_import(), once all the workflow's
        services have been imported.
        """

        original_destination_id = serialized_values.pop("destination_service_id", None)

        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        if original_destination_id is not None:
            id_mapping.setdefault("goto_destination_services", {})[service.id] = (
                original_destination_id
            )

        return service

    def after_import(self, instance, id_mapping, **kwargs):
        """
        Performs the second-pass remap of the destination service reference.

        By this point every service of the workflow has been imported, so
        id_mapping["services"] can resolve every jump destination.

        When the destination service was part of this import - e.g. a full
        workflow duplicate - it is remapped to the newly imported service. For a
        partial duplicate, which copies just this Go to service and leaves the
        destination service in place, the destination is carried over unchanged
        so the duplicate jumps to the same place as the original. The link is
        only reset when the destination service is genuinely absent from this
        import.
        """

        updated_models = super().after_import(instance, id_mapping, **kwargs)

        pending_destinations = id_mapping.get("goto_destination_services", {})
        if instance.id in pending_destinations:
            original_destination_id = pending_destinations[instance.id]
            service_mapping = id_mapping.get("services", {})
            # A partial duplicate seeds the service mapping with a MirrorDict,
            # whose `get` echoes back any unmapped id, so the destination is
            # carried over unchanged. A regular dict returns None instead.
            instance.destination_service_id = service_mapping.get(
                original_destination_id
            )
            updated_models.add(instance)

        return updated_models

    def get_schema_name(self, service: CoreGotoService) -> str:
        return f"CoreGoto{service.id}Schema"

    def generate_schema(
        self,
        service: CoreGotoService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        properties = {}
        if allowed_fields is None or "condition" in allowed_fields:
            properties["condition"] = {
                "type": "boolean",
                "title": _("Condition"),
                "description": _(
                    "Whether the condition evaluated to true and the jump was followed."
                ),
            }

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def formulas_to_resolve(self, service: CoreGotoService) -> list[FormulaToResolve]:
        return [
            FormulaToResolve(
                "condition",
                service.condition,
                lambda x: ensure_boolean(x, False),
                'property "condition"',
            )
        ]

    def _condition_is_set(self, service: CoreGotoService) -> bool:
        """
        Whether a condition formula has actually been configured. An unset
        condition means the jump is unconditional, so it must be distinguished
        from a configured condition that resolves to false (which suppresses
        the jump). The resolved boolean alone can't tell these two apart, as
        both arrive as `False`.
        """

        formula = (service.condition or {}).get("formula") or ""
        # a formula of just white spaces should be considered unset
        return bool(formula.strip())

    def dispatch_data(
        self,
        service: CoreGotoService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Decides whether to follow the jump to the configured destination. The
        jump is followed when no condition has been configured (an unconditional
        jump) or when the condition resolves to true. It is only skipped when a
        condition is set and explicitly resolves to false.

        This only resolves the intent to jump; how the jump is validated against
        the graph, and whether it should be suppressed (e.g. while simulating),
        is decided by the consumer that owns the graph. The returned
        destination_service_id is a plain reference to the configured destination
        service, which the consumer resolves within its own graph.
        """

        # An empty condition means "always jump"; only a configured condition
        # that resolves to false can prevent it.
        should_jump = resolved_values["condition"] or not self._condition_is_set(
            service
        )
        destination_service_id = None
        if should_jump:
            if service.destination_service_id is None:
                raise ServiceImproperlyConfiguredDispatchException(
                    "No destination has been configured for this service."
                )
            destination_service_id = service.destination_service_id

        return {
            "destination_service_id": destination_service_id,
            "data": {"condition": bool(should_jump)},
        }

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(
            destination_service_id=data["destination_service_id"], data=data["data"]
        )


def format_max_wait(seconds: int) -> str:
    """
    States the Wait node's maximum as its form does: in the largest unit that
    holds it a whole number of times, among days, hours and minutes, and in
    seconds when it is not a whole number of minutes.
    """

    for unit_seconds, unit in (
        (24 * 60 * 60, "day"),
        (60 * 60, "hour"),
        (60, "minute"),
    ):
        if seconds >= unit_seconds and seconds % unit_seconds == 0:
            count = seconds // unit_seconds
            return f"{count} {unit}" if count == 1 else f"{count} {unit}s"
    return "1 second" if seconds == 1 else f"{seconds} seconds"


class CoreWaitServiceType(CoreServiceType):
    """
    Pauses for a number of seconds (`duration` mode) or until a date and time
    (`until` mode).

    The service never sleeps itself: it returns a `PendingDispatch` naming the
    time to resume at, and the consumer that dispatched it parks the dispatch
    and calls `resume_dispatch()` once that time has passed. Only the active
    mode's formula is resolved, the other one is kept as it is.
    """

    type = "wait"
    model_class = CoreWaitService
    dispatch_types = [DispatchTypes.ACTION]
    allowed_fields = ["seconds", "mode", "until", "timezone"]
    serializer_field_names = ["seconds", "mode", "until", "timezone"]
    simple_formula_fields = ["seconds", "until"]

    class SerializedDict(ServiceDict):
        seconds: str
        mode: str
        until: str
        timezone: str

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "seconds": FormulaSerializerField(
                help_text=CoreWaitService._meta.get_field("seconds").help_text,
                required=False,
                default="",
            ),
            "mode": serializers.ChoiceField(
                choices=WAIT_MODE.choices,
                required=False,
                help_text=CoreWaitService._meta.get_field("mode").help_text,
            ),
            "until": FormulaSerializerField(
                help_text=CoreWaitService._meta.get_field("until").help_text,
                required=False,
                default="",
            ),
            "timezone": serializers.CharField(
                required=False,
                help_text=CoreWaitService._meta.get_field("timezone").help_text,
            ),
        }

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[CoreWaitService] = None,
    ) -> Dict[str, Any]:
        """
        The `timezone` is validated here so that an unknown one can't be
        persisted, as it would then fail every dispatch in `until` mode.

        :param values: The values to prepare.
        :param user: The user creating or updating the service.
        :param instance: The existing service instance, if updating.
        :return: The prepared values.
        """

        service_timezone = values.get("timezone", None)
        if service_timezone is not None and service_timezone not in get_timezones():
            raise ServiceMisconfigured(
                f"The timezone `{service_timezone}` is not a valid timezone."
            )

        return super().prepare_values(values, user, instance)

    def outdates_sample_data(self, changes: Dict[str, Tuple]) -> bool:
        """
        The sample data holds what the mode the service was tested in returns:
        `seconds` in `duration` mode, `wait_until` in `until` mode. It says
        nothing about the other mode.
        """

        return "mode" in changes or super().outdates_sample_data(changes)

    def get_schema_name(self, service: CoreWaitService) -> str:
        return f"Wait{service.id}Schema"

    def generate_schema(
        self,
        service: CoreWaitService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        properties = {}
        if service.mode == WAIT_MODE.UNTIL:
            if allowed_fields is None or "wait_until" in allowed_fields:
                properties["wait_until"] = {
                    "type": "string",
                    "format": "date-time",
                    "title": _("Wait until"),
                    "description": _("The date and time the node waited until."),
                }
        elif allowed_fields is None or "seconds" in allowed_fields:
            properties["seconds"] = {
                "type": "integer",
                "title": _("Seconds"),
                "description": _("The number of seconds waited."),
            }
        if allowed_fields is None or "resumed_at" in allowed_fields:
            properties["resumed_at"] = {
                "type": "string",
                "format": "date-time",
                "title": _("Resumed at"),
                "description": _("When the wait ended."),
            }

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    @staticmethod
    def _ensure_until(value: Any) -> datetime:
        """
        Only a date and time, or a date, is a valid target. An empty value is
        never read as "now", and nothing else is parsed or guessed: a number is
        not a timestamp. A list, which a path through all the items of a list
        gives, even of one item, is not a single date and time either.

        Whitespace around a text value is ignored, such as a space typed after a
        field in the formula: it never changes which date is meant. A value of
        only whitespace is empty.
        """

        if isinstance(value, str):
            value = value.strip()
        if value is None or value == "":
            raise ValidationError("The value is required")
        if isinstance(value, list):
            raise ValidationError(
                "The value is a list, not a single date. Select one item of the "
                "list instead of all of them, or place the Wait node inside an "
                "Iterator to wait for each item."
            )
        return ensure_datetime(value)

    def formulas_to_resolve(self, service: CoreWaitService) -> list[FormulaToResolve]:
        # Only the active mode's formula is resolved, whatever the other holds.
        if service.mode == WAIT_MODE.UNTIL:
            return [
                FormulaToResolve(
                    "until",
                    service.until,
                    self._ensure_until,
                    'property "until"',
                )
            ]

        # Only a whole, non-negative number of seconds is a valid wait. An
        # empty, text, boolean, fractional or negative value is a value error:
        # it is never rounded or clamped.
        return [
            FormulaToResolve(
                "seconds",
                service.seconds,
                lambda value: ensure_integer(
                    value, allow_empty=False, allow_negative=False
                ),
                'property "seconds"',
            )
        ]

    def _wait_result(self, seconds: int) -> Dict[str, Any]:
        return {"seconds": seconds, "resumed_at": timezone.now().isoformat()}

    def _wait_until_result(self, wait_until: str) -> Dict[str, Any]:
        return {"wait_until": wait_until, "resumed_at": timezone.now().isoformat()}

    def _dispatch_until(
        self,
        service: CoreWaitService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any] | PendingDispatch:
        target = resolved_values["until"]

        # A value without an offset, such as a typed date and time or a date
        # without a time, is read in the node's zone. A value with an offset is
        # used as it is.
        if timezone.is_naive(target):
            zone_name = service.timezone or WAIT_TIMEZONE_DEFAULT
            try:
                zone = ZoneInfo(zone_name)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ServiceImproperlyConfiguredDispatchException(
                    f"The timezone `{zone_name}` is not a valid timezone."
                ) from exc
            target = target.replace(tzinfo=zone)
        try:
            target = target.astimezone(UTC)
        except OverflowError:
            # The offset takes the value out of the years a datetime can hold,
            # so it is within a day of the first or the last moment there is:
            # that moment stands for it. It is then a past target or one over
            # the maximum, like any other date.
            bound = datetime.min if target.year == MINYEAR else datetime.max
            target = bound.replace(tzinfo=UTC)

        remaining = (target - timezone.now()).total_seconds()
        max_seconds = settings.AUTOMATION_WAIT_MAX_SECONDS
        if remaining > max_seconds:
            raise ServiceImproperlyConfiguredDispatchException(
                f"The wait until {target.isoformat()} exceeds the maximum of "
                f"{format_max_wait(max_seconds)}."
            )

        # A simulation never waits, and a target that is now or past has
        # nothing to wait for: both complete at once.
        if dispatch_context.use_sample_data or remaining <= 0:
            return self._wait_until_result(target.isoformat())

        # Spread runs waiting for the same moment with a random delay, only
        # ever after the target. The delay is at most a tenth of the wait, so
        # a short wait such as `now() + 5 seconds` stays close to its target,
        # and at most the setting, which a long wait reaches. The maximum check
        # above and the `wait_until` in the state use the target before the
        # delay.
        jitter_max_seconds = min(
            settings.AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS,
            remaining * WAIT_UNTIL_JITTER_FRACTION,
        )
        resume_at = target
        if jitter_max_seconds > 0:
            resume_at = target + timedelta(
                seconds=random.uniform(0, jitter_max_seconds)  # nosec: B311
            )

        return PendingDispatch(
            resume_at=resume_at, state={"wait_until": target.isoformat()}
        )

    def dispatch_data(
        self,
        service: CoreWaitService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any] | PendingDispatch:
        if service.mode == WAIT_MODE.UNTIL:
            return self._dispatch_until(service, resolved_values, dispatch_context)

        seconds = resolved_values["seconds"]
        max_seconds = settings.AUTOMATION_WAIT_MAX_SECONDS
        if seconds > max_seconds:
            # The input is in seconds, so the maximum is too, with a larger unit
            # next to it when there is one, as the form states it.
            maximum = format_max_wait(max_seconds)
            if max_seconds >= 60 and max_seconds % 60 == 0:
                maximum = f"{max_seconds} seconds ({maximum})"
            raise ServiceImproperlyConfiguredDispatchException(
                f"The wait of {seconds} seconds exceeds the maximum of {maximum}."
            )

        # A simulation never waits, and a wait of zero seconds has nothing to
        # wait for: both complete at once.
        if dispatch_context.use_sample_data or seconds == 0:
            return self._wait_result(seconds)

        return PendingDispatch(
            resume_at=timezone.now() + timedelta(seconds=seconds),
            state={"seconds": seconds},
        )

    def dispatch_transform(
        self, data: Dict[str, Any] | PendingDispatch
    ) -> DispatchResult:
        if isinstance(data, PendingDispatch):
            return DispatchResult(pending=data)
        return DispatchResult(data=data)

    def resume_dispatch(
        self,
        service: CoreWaitService,
        state: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        # The state says what was waited for, not the service's mode, which may
        # have changed while the run was waiting.
        if "wait_until" in state:
            return DispatchResult(data=self._wait_until_result(state["wait_until"]))
        return DispatchResult(data=self._wait_result(state["seconds"]))


class CorePeriodicTriggerServiceType(TriggerServiceTypeMixin, CoreServiceType):
    type = "periodic"
    model_class = CorePeriodicService

    allowed_fields = [
        "interval",
        "timezone",
        "minute",
        "hour",
        "day_of_week",
        "day_of_month",
    ]

    serializer_field_names = [
        "interval",
        "timezone",
        "minute",
        "hour",
        "day_of_week",
        "day_of_month",
    ]

    serializer_field_overrides = {
        "interval": serializers.ChoiceField(
            choices=PERIODIC_INTERVAL_CHOICES,
            required=False,
            allow_null=True,
            help_text=CorePeriodicService._meta.get_field("interval").help_text,
        ),
        "timezone": serializers.CharField(
            required=False,
            help_text=CorePeriodicService._meta.get_field("timezone").help_text,
        ),
        "minute": serializers.IntegerField(
            min_value=0,
            max_value=59,
            required=False,
            allow_null=True,
            help_text=CorePeriodicService._meta.get_field("minute").help_text,
        ),
        "hour": serializers.IntegerField(
            min_value=0,
            max_value=23,
            required=False,
            allow_null=True,
            help_text=CorePeriodicService._meta.get_field("hour").help_text,
        ),
        "day_of_week": serializers.IntegerField(
            min_value=0,
            max_value=6,
            required=False,
            allow_null=True,
            help_text=CorePeriodicService._meta.get_field("day_of_week").help_text,
        ),
        "day_of_month": serializers.IntegerField(
            min_value=1,
            max_value=31,
            required=False,
            allow_null=True,
            help_text=CorePeriodicService._meta.get_field("day_of_month").help_text,
        ),
    }

    def __init__(self):
        super().__init__()
        self._cancel_periodic_task = lambda: None

    class SerializedDict(ServiceDict):
        interval: str
        timezone: str
        minute: int
        hour: int
        day_of_week: int
        day_of_month: int

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[CorePeriodicService] = None,
    ) -> Dict[str, Any]:
        """
        Responsible for preparing and validating the periodic service values.
        If the `interval` ends up as `MINUTE`, it ensures that the `minute` value
        is greater than or equal to the minimum allowed value defined in the settings.
        The `timezone` is validated here so that an unknown one can't be persisted,
        as it would then raise every time the schedule is calculated.

        :param values: The values to prepare.
        :param user: The user creating or updating the service.
        :param instance: The existing service instance, if updating.
        :return: The prepared values.
        """

        # The minimum applies to the schedule that ends up saved. A partial update
        # only carries the fields that change, so the other one is read from the
        # saved service, or from the model's defaults for a service that's being
        # created. Otherwise `interval` and `minute` sent in separate requests
        # would each pass on their own. An update that touches neither isn't
        # checked, so a service that's already under the minimum can still have
        # its other properties changed.
        if "interval" in values or "minute" in values:
            saved = instance or CorePeriodicService()
            interval = values.get("interval", saved.interval)
            minute = values.get("minute", saved.minute)
            if (
                interval == PERIODIC_INTERVAL_MINUTE
                and minute is not None
                and minute < settings.INTEGRATIONS_PERIODIC_MINUTE_MIN
            ):
                raise ServiceMisconfigured(
                    "The `minute` value must be greater "
                    f"or equal to {settings.INTEGRATIONS_PERIODIC_MINUTE_MIN}."
                )

        service_timezone = values.get("timezone", None)
        if service_timezone is not None and service_timezone not in get_timezones():
            raise ServiceMisconfigured(
                f"The timezone `{service_timezone}` is not a valid timezone."
            )

        return super().prepare_values(values, user, instance)

    def arm(self, service: CorePeriodicService) -> None:
        """
        Schedules the next run from now. A service without an interval hasn't
        been configured yet, so it has no schedule and nothing is written.

        :param service: The periodic service to schedule.
        """

        if not service.interval:
            return

        service.next_run_at = calculate_next_periodic_run(
            interval=service.interval,
            minute=service.minute,
            hour=service.hour,
            day_of_week=service.day_of_week,
            day_of_month=service.day_of_month,
            tz=service.timezone,
        )
        service.save(update_fields=["next_run_at"])

    def can_be_immediately_dispatched(self, service):
        return True

    def get_timezone_name(self, service: CorePeriodicService) -> str:
        """
        :param service: The periodic service.
        :return: The timezone its schedule runs in.
        """

        return service.timezone or PERIODIC_TIMEZONE_DEFAULT

    def _setup_periodic_task(self, sender, **kwargs):
        """
        Responsible for adding the periodic task to call due periodic services.

        :param sender: The sender of the signal.
        """

        from baserow.contrib.integrations.tasks import (
            call_periodic_services_that_are_due,
        )

        sender.add_periodic_task(
            settings.INTEGRATIONS_PERIODIC_TASK_CRONTAB,
            call_periodic_services_that_are_due.s(),
            name="periodic-service-type-task",
        )

        self._cancel_periodic_task = lambda: sender.control.revoke(
            "periodic-service-type-task", terminate=True
        )

    def connect(self) -> None:
        """
        Schedules the beat task once Celery finalizes.
        """

        celery_app.on_after_finalize.connect(self._setup_periodic_task)

    def disconnect(self) -> None:
        """
        Stops scheduling the beat task and cancels it if it was scheduled.
        """

        celery_app.on_after_finalize.disconnect(self._setup_periodic_task)
        self._cancel_periodic_task()
        self._cancel_periodic_task = lambda: None

    def _localize(
        self, service: CorePeriodicService, value: Optional[datetime]
    ) -> Optional[str]:
        """
        Formats a run timestamp in the service's own timezone. The instant is
        unchanged and the string keeps its UTC offset, so downstream formulas
        parse it as before, but a user scheduling "23:30 Europe/London" sees
        23:30 in the payload rather than the UTC equivalent.

        :param service: The service whose timezone the value is formatted in.
        :param value: The timestamp to format, or `None` if there isn't one.
        :return: An ISO 8601 string, or `None`.
        """

        if value is None:
            return None

        zone = ZoneInfo(service.timezone or PERIODIC_TIMEZONE_DEFAULT)
        return value.astimezone(zone).isoformat()

    def _get_dispatch_payload(self, service: CorePeriodicService) -> Dict[str, str]:
        return {
            "triggered_at": self._localize(service, service.last_periodic_run),
            "next_run_at": self._localize(service, service.next_run_at),
        }

    def _get_simulation_payload(self, service: CorePeriodicService) -> Dict[str, str]:
        now = timezone.now().replace(second=0, microsecond=0)
        next_run = calculate_next_periodic_run(
            interval=service.interval,
            minute=service.minute,
            hour=service.hour,
            day_of_week=service.day_of_week,
            day_of_month=service.day_of_month,
            from_time=now,
            tz=service.timezone,
        )
        return {
            "triggered_at": self._localize(service, now),
            "next_run_at": self._localize(service, next_run),
        }

    def dispatch_data(
        self,
        service: CorePeriodicService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, str]:
        """
        Responsible for dispatching a single periodic service. In practice we
        dispatch all periodic services that are due in one go so this method just
        calls `dispatch_all` with a list containing the single service.

        :param service: The CorePeriodicService instance to dispatch.
        :param resolved_values: The resolved values from the service's formulas.
        :param dispatch_context: The context in which the service is being dispatched.
        """

        if dispatch_context.event_payload is not None:
            return dispatch_context.event_payload

        return self._get_simulation_payload(service)

    def get_periodic_services_that_are_due(
        self, current: datetime = None
    ) -> QuerySet[CorePeriodicService]:
        """
        Responsible for fetching all periodic services which are due to be run at the
        given time. It also locks these services to prevent multiple workers from
        dispatching the same service.

        :param current: The current time to compare the `next_run_at` field to.
            If not provided, it will default to the current time.
        :return: A queryset of `CorePeriodicService` instances which are due to be run.
        """

        # If we haven't been given the current time, get it.
        current = current or timezone.now()

        return (
            CorePeriodicService.objects.filter(
                # A service without an interval hasn't been configured yet, so it
                # has no schedule to be due against.
                Q(interval__isnull=False),
                # Publishing sets `next_run_at` during import. Draft services and
                # records created before that behavior can still have a null value.
                # Treat them as due so the parent can select dispatchable services;
                # any dispatched service is rescheduled below.
                Q(next_run_at__lte=current.replace(second=0, microsecond=0))
                | Q(next_run_at__isnull=True),
            )
            .select_for_update(
                of=("self",),
                skip_locked=True,
            )
            .using(router.db_for_write(CorePeriodicService))
            .order_by("id")
        )

    def call_periodic_services_that_are_due(self):
        """
        Responsible for finding all periodic services that are due. This will likely
        result in services which are due, but not dispatchable, it is up to the parent
        instance (e.g. automation trigger) to determine if the due service is *also*
        dispatchable (e.g. a trigger wants to know if the workflow is published).

        Only services which were dispatched will be included in the bulk-update, where
        the two date fields are refreshed for their next run.
        """

        # Truncate to minute precision for consistent comparisons
        now = timezone.now().replace(second=0, microsecond=0)

        # Determine which services are due to be run. This is not an exhaustive list,
        # it's possible only a subset of these will actually be dispatched.
        periodic_services_due = self.get_periodic_services_that_are_due(now)

        # This list will contain the definitive list of services that were marked
        # for dispatching by the parent, and which we will update the `next_run_at` and
        # `last_periodic_run` fields for.
        periodic_services_dispatched = []

        def _get_service_payload(
            dispatched_service: CorePeriodicService,
        ) -> Dict[str, str]:
            """
            Responsible for returning this service's specific payload,
            and also creating a list of our due services which were *also*
            deemed to be dispatchable by the parent.

            :param dispatched_service: The service which will be dispatched.
            :return: The payload to dispatch for this service.
            """

            # Calculate next run from the current `next_run_at` (not from 'now').
            # This prevents drift even if the service runs late.
            # If the service ran *very* late (e.g. it was scheduled, but the server
            # was down, and we didn't run any services), keep advancing until we get
            # a future time. For example:
            # - A service is scheduled to run every minute.
            #   The next run is scheduled for 10:00:00.
            # - The server is down, and we only restart it at 10:05:00.
            # - When we restart, we run the service (as 10:00:00 <= 10:05:00).
            # - The next run would technically be scheduled for 10:01:00, but that time
            #   is also in the past. So we keep advancing until we find a future time
            #  (10:06:00 in this case).
            next_run = dispatched_service.next_run_at or now
            while next_run <= now:
                next_run = calculate_next_periodic_run(
                    interval=dispatched_service.interval,
                    minute=dispatched_service.minute,
                    hour=dispatched_service.hour,
                    day_of_week=dispatched_service.day_of_week,
                    day_of_month=dispatched_service.day_of_month,
                    tz=dispatched_service.timezone,
                    from_time=next_run,
                )

            dispatched_service.next_run_at = next_run
            dispatched_service.last_periodic_run = now

            periodic_services_dispatched.append(dispatched_service)
            return self._get_dispatch_payload(dispatched_service)

        # Every service that is due is called in the same transaction, so a
        # workflow that fails to start is isolated rather than rolling back all the
        # others with it.
        self.on_event(
            periodic_services_due,
            _get_service_payload,
            isolate_failures=True,
        )

        if periodic_services_dispatched:
            CorePeriodicService.objects.bulk_update(
                periodic_services_dispatched, ["next_run_at", "last_periodic_run"]
            )

    def get_schema_name(self, service: CorePeriodicService) -> str:
        return f"Periodic{service.id}Schema"

    def generate_schema(
        self,
        service: CorePeriodicService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": {
                "triggered_at": {
                    "type": "string",
                    "title": _("Previous scheduled run"),
                },
                "next_run_at": {
                    "type": "string",
                    "title": _("Next scheduled run"),
                },
            },
        }


class CoreResponseServiceType(CoreServiceType):
    type = "response"
    model_class = CoreResponseService
    dispatch_types = [DispatchTypes.ACTION]

    allowed_fields = [
        "status_code",
        "body_type",
        "body",
    ]

    serializer_field_names = [
        "status_code",
        "body_type",
        "body",
        "headers",
    ]

    request_serializer_field_names = [
        "status_code",
        "body_type",
        "body",
        "headers",
    ]

    class SerializedDict(ServiceDict):
        status_code: BaserowFormulaObject
        body_type: str
        body: BaserowFormulaObject
        headers: List[Dict[str, str | BaserowFormulaObject]]

    simple_formula_fields = ["status_code", "body"]

    @property
    def serializer_field_overrides(self):
        from baserow.contrib.integrations.core.api.serializers import (
            CoreResponseHeaderSerializer,
        )
        from baserow.core.formula.serializers import FormulaSerializerField

        status_code_field = FormulaSerializerField(
            required=False,
            help_text=CoreResponseService._meta.get_field("status_code").help_text,
        )
        status_code_field.default = BaserowFormulaObject.create(
            "204", mode=BASEROW_FORMULA_MODE_RAW
        )

        return {
            "status_code": status_code_field,
            "body_type": serializers.ChoiceField(
                choices=RESPONSE_BODY_TYPE.choices,
                required=False,
                default=RESPONSE_BODY_TYPE.EMPTY,
                help_text=CoreResponseService._meta.get_field("body_type").help_text,
            ),
            "body": FormulaSerializerField(
                required=False,
                default="",
                help_text=CoreResponseService._meta.get_field("body").help_text,
            ),
            "headers": CoreResponseHeaderSerializer(
                many=True,
                required=False,
                help_text="The headers for the response.",
            ),
        }

    def after_create(
        self,
        instance: CoreResponseService,
        values: Dict,
    ):
        if "headers" in values:
            instance.headers.all().delete()
            CoreResponseHeader.objects.bulk_create(
                [
                    CoreResponseHeader(
                        service=instance,
                        key=header["key"],
                        value=header["value"],
                    )
                    for header in values["headers"]
                ]
            )

    def after_update(
        self,
        instance,
        values,
        changes: Dict[str, Tuple],
    ):
        return self.after_create(instance, values)

    def formula_generator(
        self, service: CoreResponseService
    ) -> Generator[str | Instance, str, None]:
        yield from super().formula_generator(service)

        for header in service.headers.all():
            new_formula = yield BaserowFormulaObject.to_formula(header.value)
            if new_formula is not None:
                header.value = new_formula
                yield header

    def serialize_property(
        self,
        service: CoreResponseService,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        if prop_name == "headers":
            if getattr(import_export_config, "exclude_sensitive_data", False):
                return []
            return [
                {
                    "key": header.key,
                    "value": header.value,
                }
                for header in service.headers.all()
            ]

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def create_instance_from_serialized(
        self,
        serialized_values,
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        headers = serialized_values.pop("headers", [])

        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        CoreResponseHeader.objects.bulk_create(
            [
                CoreResponseHeader(
                    **header,
                    service=service,
                )
                for header in headers
            ]
        )

        return service

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).prefetch_related("headers")

    def formulas_to_resolve(
        self, service: CoreResponseService
    ) -> list[FormulaToResolve]:
        formulas = []

        formulas.append(
            FormulaToResolve(
                "status_code",
                service.status_code,
                ensure_http_status_code,
                "'status_code' property",
            )
        )

        if service.body_type != RESPONSE_BODY_TYPE.EMPTY:
            body_ensurer = ensure_string
            if (
                service.body_type == RESPONSE_BODY_TYPE.JSON
                and service.body.get("mode") != BASEROW_FORMULA_MODE_ADVANCED
            ):
                body_ensurer = partial(ensure_deserialized_json, strict=True)
            elif service.body_type == RESPONSE_BODY_TYPE.JSON:
                body_ensurer = ensure_json_serializable
            formulas.append(
                FormulaToResolve(
                    "body",
                    service.body,
                    body_ensurer,
                    "'body' property",
                )
            )

        formulas.extend(
            FormulaToResolve(
                f"header_{header.id}",
                header.value,
                ensure_http_header_value,
                f"'{header.key}' header",
            )
            for header in service.headers.all()
        )

        return formulas

    def should_resolve_service_formula(
        self,
        service: CoreResponseService,
        formula: FormulaToResolve,
        resolved_values: Dict[str, Any],
    ) -> bool:
        return not (formula.key == "body" and resolved_values.get("status_code") == 204)

    def _normalize_response_body(
        self,
        body_type: str,
        resolved_values: Dict[str, Any],
    ) -> Any:
        if body_type == RESPONSE_BODY_TYPE.EMPTY:
            return None
        if body_type == RESPONSE_BODY_TYPE.TEXT:
            return ensure_string(resolved_values.get("body"), allow_empty=True)
        return resolved_values.get("body")

    def dispatch_data(
        self,
        service: CoreResponseService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        from baserow.contrib.automation.history.models import (
            AutomationWorkflowHistoryResponse,
        )

        workflow_history = getattr(dispatch_context, "history", None)
        if workflow_history is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "Response services can only be dispatched from automation workflows."
            )

        source_node = getattr(service, "automation_workflow_node", None)
        headers = {
            header.key: resolved_values[f"header_{header.id}"]
            for header in service.headers.all()
            if header.key
        }
        status_code = resolved_values["status_code"]
        body_type = (
            RESPONSE_BODY_TYPE.EMPTY if status_code == 204 else service.body_type
        )
        body = self._normalize_response_body(body_type, resolved_values)

        try:
            with transaction.atomic():
                AutomationWorkflowHistoryResponse.objects.create(
                    workflow_history=workflow_history,
                    status_code=status_code,
                    headers=headers,
                    body=body,
                    body_type=body_type,
                    source_node=source_node,
                    is_default=False,
                )
                created = True
        except IntegrityError:
            created = False

        return {
            "data": {
                "response_written": created,
                "ignored": not created,
                "status_code": status_code,
                "headers": headers,
                "body": body,
                "body_type": body_type,
            }
        }

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(data=data["data"])


def _exclude_test_run_copies(queryset: QuerySet) -> QuerySet:
    """
    Leaves out the trigger services of a test run's copy of an automation
    workflow. A copy gets its own address, but one made by an earlier version, for
    instance while a deploy still runs it, can share the live version's address
    and be newer, so it would otherwise receive that address's real events.

    :param queryset: The trigger services to filter.
    :return: The trigger services, without those of test run copies.
    """

    from baserow.contrib.automation.workflows.constants import WorkflowState

    return queryset.exclude(
        automation_workflow_node__workflow__state=WorkflowState.TEST_CLONE
    )


class CoreHTTPTriggerServiceType(TriggerServiceTypeMixin, ServiceType):
    type = "http_trigger"
    model_class = CoreHTTPTriggerService

    allowed_fields = [
        "exclude_get",
        "is_public",
        "wait_for_response",
        "response_timeout_seconds",
    ]
    serializer_field_names = [
        "uid",
        "exclude_get",
        "is_public",
        "wait_for_response",
        "response_timeout_seconds",
    ]
    request_serializer_field_names = [
        "exclude_get",
        "wait_for_response",
        "response_timeout_seconds",
    ]
    # Anyone who knows the uid can call the webhook of the exported trigger.
    sensitive_fields = ["uid"]

    class SerializedDict(ServiceDict):
        uid: str
        exclude_get: bool
        is_public: bool
        wait_for_response: bool
        response_timeout_seconds: int

    @property
    def serializer_field_overrides(self):
        return {
            "response_timeout_seconds": serializers.IntegerField(
                required=False,
                min_value=1,
                max_value=settings.AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS,
                default=10,
                help_text=CoreHTTPTriggerService._meta.get_field(
                    "response_timeout_seconds"
                ).help_text,
            ),
            "wait_for_response": serializers.BooleanField(
                required=False,
                default=False,
                help_text=CoreHTTPTriggerService._meta.get_field(
                    "wait_for_response"
                ).help_text,
            ),
        }

    def get_api_urls(self) -> List[path]:
        return [
            path(
                r"webhooks/<uuid:webhook_uid>/",
                CoreHTTPTriggerView.as_view(),
                name="http_trigger",
            ),
        ]

    def serialize_property(
        self,
        service: CoreHTTPTriggerService,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        """
        Responsible for serializing the trigger's properties.

        :param service: The CoreHTTPTriggerService service.
        :param prop_name: The property name we're serializing.
        :param files_zip: The zip file containing the files.
        :param storage: The storage to use for the files.
        :param cache: The cache to use for the files.
        """

        if prop_name == "uid":
            return str(service.uid)

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def process_webhook_request(
        self, webhook_uid: uuid.uuid4, request_data: Dict[str, Any], simulate: bool
    ) -> tuple[CoreHTTPTriggerService, Optional["AutomationWorkflowHistory"]]:
        """
        Finds a CoreHTTPTriggerService instance by its webhook UUID and calls
        the on_event handler to process it.

        :param webhook_uid: The UUID of the service.
        :param request_data: A dict containing the parsed headers, body, etc
            of the webhook request.
        :param simulate: True if the request was for testing the webhook
            service, otherwise False. If False, tries to get the published
            version of the service.
        :raises CoreHTTPTriggerServiceDoesNotExist: When the webhook_uid
            isn't valid.
        :raises CoreHTTPTriggerServiceMethodNotAllowed: When the http
            method isn't allowed for this service.
        """

        # When the service is published, the previous published service may
        # be kept (e.g. see `AutomationWorkflowHandler::publish()`). Since the
        # uid is the same between the two, a filter is necessary to fetch only
        # the latest published service.
        service = (
            _exclude_test_run_copies(
                self.model_class.objects.filter(uid=webhook_uid, is_public=not simulate)
            )
            .order_by("-id")
            .first()
        )

        if not service:
            raise CoreHTTPTriggerServiceDoesNotExist(uid=webhook_uid)

        if request_data["method"] == "GET" and service.exclude_get:
            raise CoreHTTPTriggerServiceMethodNotAllowed()

        with transaction.atomic():
            histories = self.on_event([service], request_data)
        history = histories[0] if histories else None
        return service, history

    def generate_schema(
        self,
        service: CoreHTTPTriggerService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        properties = {}

        if (allowed_fields is None or "body" in allowed_fields) and service.sample_data:
            schema_builder = SchemaBuilder()
            schema_builder.add_object(
                service.sample_data.get("data", {}).get("body", {})
            )
            schema = schema_builder.to_schema()

            properties |= {
                "body": schema
                | {
                    "title": "Body",
                }
            }

        if allowed_fields is None or "raw_body" in allowed_fields:
            properties |= {
                "raw_body": {
                    "type": "string",
                    "title": "Raw body",
                },
            }

        if (
            allowed_fields is None or "query_params" in allowed_fields
        ) and service.sample_data:
            schema_builder = SchemaBuilder()
            schema_builder.add_object(
                service.sample_data.get("data", {}).get("query_params", {})
            )
            schema = schema_builder.to_schema()

            properties |= {
                "query_params": schema
                | {
                    "title": "Query parameters",
                }
            }

        if allowed_fields is None or "headers" in allowed_fields:
            schema = {}
            if service.sample_data:
                schema_builder = SchemaBuilder()
                schema_builder.add_object(
                    service.sample_data.get("data", {}).get("headers", {})
                )
                schema = schema_builder.to_schema()

            properties.update(
                **{
                    "headers": {
                        "type": "object",
                        "properties": {
                            "Content-Type": {
                                "type": "string",
                                "description": "The MIME type of the request body",
                            },
                            "Content-Length": {
                                "type": "number",
                                "description": "The length of the request body in octets (8-bit bytes)",
                            },
                            "ETag": {
                                "type": "string",
                                "description": "An identifier for a specific version of "
                                "a resource",
                            },
                        },
                        "title": "Headers",
                    }
                    | schema,
                },
            )

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Dict[str, str]],
        import_export_config: Optional[ImportExportConfig] = None,
        **kwargs,
    ) -> CoreHTTPTriggerService:
        """
        Publishing the live version keeps the uid, so the published URL is the
        one shown next to the draft, without activating the copy. Every other import
        (duplicating, installing a template, importing an exported application,
        a test run's copy) gets its own uid, since the newest public service
        with a uid receives that URL's requests.

        :param parent: The parent of the imported service.
        :param serialized_values: The exported values.
        :param id_mapping: The map of exported ids to newly created ids.
        :param import_export_config: The configuration of this import, if any.
        :return: The imported service.
        """

        # Import configuration first; only publication activates the trigger.
        serialized_values = {**serialized_values, "is_public": False}

        is_publishing = bool(
            import_export_config and import_export_config.is_publishing
        )
        if not is_publishing:
            serialized_values["uid"] = str(uuid.uuid4())

        return super().import_serialized(
            parent,
            serialized_values,
            id_mapping,
            import_export_config=import_export_config,
            **kwargs,
        )

    def arm(self, service: CoreHTTPTriggerService) -> None:
        """
        Makes the webhook URL answer real requests: `process_webhook_request`
        only looks up public services for non-test calls.

        :param service: The HTTP trigger service to expose.
        """

        service.is_public = True
        service.save(update_fields=["is_public"])


class CoreInboundEmailTriggerServiceType(TriggerServiceTypeMixin, ServiceType):
    type = "email_trigger"
    model_class = CoreInboundEmailTriggerService

    # The token is deliberately not part of the request serializer fields: a
    # client-chosen token could collide with another workspace's address. It
    # can only be regenerated via the `regenerate_token` flag.
    allowed_fields = ["token", "is_public"]
    serializer_field_names = [
        "token",
        "email_address",
        "test_email_address",
        "max_message_size_mb",
        "is_public",
    ]
    serializer_field_overrides = {
        "email_address": serializers.CharField(
            read_only=True,
            allow_null=True,
            help_text="The generated inbound email address of this trigger, or "
            "null when the instance has no inbound email domain configured.",
        ),
        "test_email_address": serializers.CharField(
            read_only=True,
            allow_null=True,
            help_text="The `test-` prefixed inbound email address that starts a "
            "test run of the draft workflow instead of the published one, or "
            "null when the instance has no inbound email domain configured.",
        ),
        "max_message_size_mb": serializers.IntegerField(
            read_only=True,
            help_text="The largest email, in MB, the inbound mail server of this "
            "instance accepts. Larger emails are refused during delivery.",
        ),
    }
    request_serializer_field_names = ["regenerate_token"]
    request_serializer_field_overrides = {
        "regenerate_token": serializers.BooleanField(
            write_only=True,
            required=False,
            help_text="When true, a new inbound email address is generated for "
            "this trigger.",
        ),
    }

    class SerializedDict(ServiceDict):
        token: str
        is_public: bool

    def get_api_urls(self) -> List[path]:
        return [
            path(
                r"inbound-email/",
                CoreInboundEmailWebhookView.as_view(),
                name="inbound_email",
            ),
        ]

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[CoreInboundEmailTriggerService] = None,
    ) -> Dict[str, Any]:
        if values.pop("regenerate_token", False):
            values["token"] = generate_inbound_email_token()

        return super().prepare_values(values, user, instance)

    def process_inbound_email(
        self, token: str, email: InboundEmail, simulate: bool = False
    ) -> None:
        """
        Finds the CoreInboundEmailTriggerService matching the provided token and
        calls the on_event handler for it with the email payload. The email is
        passed through as-is; the trigger doesn't care which provider sent or
        forwarded it.

        The draft and the published version of a service share the same token,
        so `simulate` decides which one is targeted, exactly like the HTTP
        trigger's `?test=true`: the `test-` prefixed address reaches the draft,
        the bare one the published version.

        :param token: The token extracted from the recipient address.
        :param email: The normalized inbound email.
        :param simulate: True when the message was sent to the `test-` address,
            targeting the draft version of the service; False targets the
            published version.
        :raises CoreInboundEmailTriggerServiceDoesNotExist: When the token doesn't
            match a service of the requested version.
        """

        # When the service is published, the previous published service may be
        # kept (e.g. see `AutomationWorkflowHandler::publish()`). Since the
        # token is the same between the two, only the latest one is used.
        service = (
            _exclude_test_run_copies(
                self.model_class.objects.filter(token=token, is_public=not simulate)
            )
            .order_by("-id")
            .first()
        )

        if not service:
            raise CoreInboundEmailTriggerServiceDoesNotExist(token)

        payload = email.to_payload()
        self.on_event([service], lambda service: payload)

    def dispatch_data(
        self,
        service: CoreInboundEmailTriggerService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ):
        # When the trigger is simulated before any real email arrived, there
        # is no event payload, so a sample email is returned instead.
        if dispatch_context.event_payload is None:
            return self._get_sample_payload(service)

        return super().dispatch_data(service, resolved_values, dispatch_context)

    def _get_sample_payload(
        self, service: CoreInboundEmailTriggerService
    ) -> Dict[str, Any]:
        return InboundEmail(
            from_=InboundEmailAddress(
                name="Sample sender", address="sender@example.com"
            ),
            to=[InboundEmailAddress(address=service.email_address or "")],
            rcpt_to=service.email_address or "",
            subject="Sample email subject",
            body_text="This is a sample email body.",
            body_html="<p>This is a sample email body.</p>",
            message_id="<sample@example.com>",
            received_at=timezone.now().isoformat(),
        ).to_payload()

    def get_schema_name(self, service: CoreInboundEmailTriggerService) -> str:
        return f"EmailTrigger{service.id}Schema"

    def generate_schema(
        self,
        service: CoreInboundEmailTriggerService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        email_address_schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string", "title": _("Name")},
                "address": {"type": "string", "title": _("Address")},
            },
        }

        properties = {
            "from": {**email_address_schema, "title": _("From")},
            "to": {
                "type": "array",
                "title": _("To"),
                "items": email_address_schema,
            },
            "cc": {
                "type": "array",
                "title": _("Cc"),
                "items": email_address_schema,
            },
            "reply_to": {
                "type": "array",
                "title": _("Reply to"),
                "items": email_address_schema,
            },
            "rcpt_to": {"type": "string", "title": _("Recipient")},
            "recipient_tag": {"type": "string", "title": _("Recipient tag")},
            "subject": {"type": "string", "title": _("Subject")},
            "body_text": {"type": "string", "title": _("Body (text)")},
            "body_html": {"type": "string", "title": _("Body (HTML)")},
            "body_text_truncated": {
                "type": "boolean",
                "title": _("Body (text) truncated"),
            },
            "body_html_truncated": {
                "type": "boolean",
                "title": _("Body (HTML) truncated"),
            },
            "message_id": {"type": "string", "title": _("Message ID")},
            "in_reply_to": {"type": "string", "title": _("In reply to")},
            "received_at": {"type": "string", "title": _("Received at")},
            "attachments": {
                "type": "array",
                "title": _("Attachments"),
                "items": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "title": _("Filename")},
                        "content_type": {
                            "type": "string",
                            "title": _("Content type"),
                        },
                        "size": {"type": "number", "title": _("Size")},
                    },
                },
            },
            "sender_validated": {
                "type": "boolean",
                "title": _("Sender validated"),
            },
            "dkim_verified_domains": {
                "type": "array",
                "title": _("DKIM verified domains"),
                "items": {"type": "string"},
            },
            "remote_ip": {"type": "string", "title": _("Remote IP")},
        }

        if allowed_fields is not None:
            properties = {
                key: value for key, value in properties.items() if key in allowed_fields
            }

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Dict[str, str]],
        import_export_config: Optional[ImportExportConfig] = None,
        **kwargs,
    ) -> CoreInboundEmailTriggerService:
        """
        Publishing the live version keeps the token, so the published address
        is the one shown next to the draft, without activating the copy. Every other
        configured import, a test run's copy included, gets a new address: the
        newest public service with a token receives that address's mail, and the
        token is the address's only secret, so keeping it would let an import of
        someone's export take over their trigger's mail.

        :param parent: The parent of the imported service.
        :param serialized_values: The exported values.
        :param id_mapping: The map of exported ids to newly created ids.
        :param import_export_config: The configuration of this import, if any.
        :return: The imported service.
        """

        # Import configuration first; only publication activates the trigger.
        serialized_values = {**serialized_values, "is_public": False}

        is_publishing = bool(
            import_export_config and import_export_config.is_publishing
        )
        if import_export_config and not is_publishing:
            serialized_values["token"] = generate_inbound_email_token()

        return super().import_serialized(
            parent,
            serialized_values,
            id_mapping,
            import_export_config=import_export_config,
            **kwargs,
        )

    def arm(self, service: CoreInboundEmailTriggerService) -> None:
        """
        Makes the inbound address deliver real mail: `process_inbound_email`
        only looks up public services for non-test addresses.

        :param service: The inbound email trigger service to expose.
        """

        service.is_public = True
        service.save(update_fields=["is_public"])


class CoreManualTriggerServiceType(TriggerServiceTypeMixin, CoreServiceType):
    type = "manual"
    model_class = CoreManualTriggerService

    allowed_fields = [
        "wait_for_response",
        "response_timeout_seconds",
    ]
    serializer_field_names = [
        "wait_for_response",
        "response_timeout_seconds",
    ]
    request_serializer_field_names = [
        "wait_for_response",
        "response_timeout_seconds",
    ]

    class SerializedDict(ServiceDict):
        wait_for_response: bool
        response_timeout_seconds: int

    @property
    def serializer_field_overrides(self):
        return {
            "response_timeout_seconds": serializers.IntegerField(
                required=False,
                min_value=1,
                max_value=settings.AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS,
                default=10,
                help_text=CoreManualTriggerService._meta.get_field(
                    "response_timeout_seconds"
                ).help_text,
            ),
            "wait_for_response": serializers.BooleanField(
                required=False,
                default=False,
                help_text=CoreManualTriggerService._meta.get_field(
                    "wait_for_response"
                ).help_text,
            ),
        }

    def can_be_immediately_dispatched(self, service: CoreManualTriggerService):
        return True

    def dispatch_data(
        self,
        service: CoreManualTriggerService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ):
        return None


class CoreIteratorServiceType(ListServiceTypeMixin, ServiceType):
    type = "iterator"
    model_class = CoreIteratorService
    dispatch_types = DispatchTypes.ACTION

    allowed_fields = [
        "source",
    ]

    serializer_field_names = [
        "source",
    ]

    class SerializedDict(ServiceDict):
        source: str

    simple_formula_fields = [
        "source",
    ]

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "source": FormulaSerializerField(
                help_text=CoreIteratorService._meta.get_field("source").help_text,
                required=False,
            ),
        }

    def get_schema_name(self, service: CoreSMTPEmailService) -> str:
        return f"Iterator{service.id}Schema"

    def generate_schema(
        self,
        service: CoreIteratorService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if (
            service.sample_data
            and "data" in service.sample_data
            and "results" in service.sample_data["data"]
            and (allowed_fields is None or "items" in allowed_fields)
        ):
            schema_builder = SchemaBuilder()
            schema_builder.add_object(service.sample_data["data"]["results"])
            schema = schema_builder.to_schema()

            # Sometimes there is no items if the array is empty
            if "items" in schema:
                return {
                    **schema,
                    "title": self.get_schema_name(service),
                }

        return None

    def formulas_to_resolve(self, service: CoreRouterService) -> list[FormulaToResolve]:
        """
        Returns the formula to resolve for this service.
        """

        return [
            FormulaToResolve(
                "source",
                service.source,
                ensure_array,
                "'source' property",
            )
        ]

    def dispatch_data(
        self,
        service: CoreSMTPEmailService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        return {"results": resolved_values["source"], "has_next_page": False}

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(data=data)


class CoreCSVFileReaderServiceType(ListServiceTypeMixin, CoreServiceType):
    type = "csv_file_reader"
    model_class = CoreCSVFileReaderService
    dispatch_types = [DispatchTypes.DATA, DispatchTypes.ACTION]

    allowed_fields = [
        "file",
        "csv",
        "input_type",
        "separator",
        "encoding",
        "first_line_is_header",
    ]

    serializer_field_names = [
        "file",
        "csv",
        "input_type",
        "separator",
        "encoding",
        "first_line_is_header",
    ]

    class SerializedDict(ServiceDict):
        file: str
        csv: str
        input_type: str
        separator: str
        encoding: str
        first_line_is_header: bool

    simple_formula_fields = [
        "file",
        "csv",
    ]

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "file": FormulaSerializerField(
                help_text=CoreCSVFileReaderService._meta.get_field("file").help_text,
                required=False,
            ),
            "csv": FormulaSerializerField(
                help_text=CoreCSVFileReaderService._meta.get_field("csv").help_text,
                required=False,
            ),
            "input_type": serializers.ChoiceField(
                choices=CSV_FILE_READER_INPUT_TYPE.choices,
                help_text=CoreCSVFileReaderService._meta.get_field(
                    "input_type"
                ).help_text,
                required=False,
            ),
            "separator": serializers.ChoiceField(
                choices=[
                    (",", "Comma"),
                    (";", "Semicolon"),
                    ("\t", "Tab"),
                    ("|", "Pipe"),
                ],
                help_text=CoreCSVFileReaderService._meta.get_field(
                    "separator"
                ).help_text,
                required=False,
            ),
            "encoding": serializers.ChoiceField(
                choices=[
                    ("utf-8", "UTF-8"),
                    ("utf-8-sig", "UTF-8 with BOM"),
                    ("latin-1", "Latin-1"),
                ],
                help_text=CoreCSVFileReaderService._meta.get_field(
                    "encoding"
                ).help_text,
                required=False,
            ),
            "first_line_is_header": serializers.BooleanField(
                help_text=CoreCSVFileReaderService._meta.get_field(
                    "first_line_is_header"
                ).help_text,
                required=False,
            ),
        }

    def get_schema_name(self, service: CoreCSVFileReaderService) -> str:
        return f"CSVFileReader{service.id}Schema"

    def generate_schema(
        self,
        service: CoreCSVFileReaderService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if (
            service.sample_data
            and "data" in service.sample_data
            and "results" in service.sample_data["data"]
            and (allowed_fields is None or "items" in allowed_fields)
        ):
            schema_builder = SchemaBuilder()
            schema_builder.add_object(service.sample_data["data"]["results"])
            schema = schema_builder.to_schema()

            if "items" in schema:
                return {
                    **schema,
                    "title": self.get_schema_name(service),
                }

        return None

    def formulas_to_resolve(
        self, service: CoreCSVFileReaderService
    ) -> list[FormulaToResolve]:
        if service.input_type == CSV_FILE_READER_INPUT_TYPE.CONTENT:
            return [
                FormulaToResolve(
                    "csv",
                    service.csv,
                    lambda value: ensure_string(value, allow_empty=False),
                    "'csv' property",
                )
            ]

        return [
            FormulaToResolve(
                "file",
                service.file,
                ensure_file,
                "'file' property",
            )
        ]

    def dispatch_data(
        self,
        service: CoreCSVFileReaderService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        if "csv" in resolved_values:
            csv_data = resolved_values["csv"]
        else:
            csv_data = self._read_csv_file(
                resolved_values["file"],
                service.encoding,
            )

        return {
            "results": self._read_csv(
                csv_data,
                service.separator,
                service.first_line_is_header,
            ),
            "has_next_page": False,
        }

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        return DispatchResult(data=data)

    def _read_csv_file(
        self,
        input_file,
        encoding: str,
    ) -> str:
        try:
            return input_file.read_bytes().decode(encoding)
        except UnicodeDecodeError as exc:
            raise ServiceImproperlyConfiguredDispatchException(
                f"The CSV file couldn't be decoded using {encoding}."
            ) from exc

    def _read_csv(
        self,
        csv_data: str,
        separator: str,
        first_line_is_header: bool,
    ) -> list[dict[str, str]]:
        try:
            csv_rows = list(csv.reader(io.StringIO(csv_data), delimiter=separator))
        except csv.Error as exc:
            raise ServiceImproperlyConfiguredDispatchException(
                f"The CSV file couldn't be read: {exc}."
            ) from exc

        if not csv_rows:
            return []

        if first_line_is_header:
            headers = [self._normalize_csv_header(header) for header in csv_rows[0]]
            return [
                self._row_to_dict(headers, row)
                for row in csv_rows[1:]
                if self._row_has_values(row)
            ]

        headers = [f"column_{index + 1}" for index in range(self._widest_row(csv_rows))]
        return [
            self._row_to_dict(headers, row)
            for row in csv_rows
            if self._row_has_values(row)
        ]

    def _row_to_dict(self, headers: list[str], row: list[str]) -> dict[str, str]:
        return {
            header or f"column_{index + 1}": row[index] if index < len(row) else ""
            for index, header in enumerate(headers)
        }

    def _normalize_csv_header(self, header: str) -> str:
        return header.removeprefix("\ufeff").strip()

    def _row_has_values(self, row: list[str]) -> bool:
        return any(value != "" for value in row)

    def _widest_row(self, rows: list[list[str]]) -> int:
        return max((len(row) for row in rows), default=0)


class CoreStartWorkflowServiceType(CoreServiceType):
    type = "start_workflow"
    model_class = CoreStartWorkflowService
    dispatch_types = [DispatchTypes.ACTION]

    WORKFLOW_DOES_NOT_EXIST_ERROR = "The workflow with ID {workflow_id} does not exist."
    TRIGGER_NOT_ON_DEMAND_ERROR = (
        "Only workflows whose trigger can start on demand, such as a manual "
        "or periodic trigger, can be started."
    )

    allowed_fields = ["workflow"]
    serializer_field_names = ["workflow_id"]
    serializer_field_overrides = {
        "workflow_id": serializers.IntegerField(
            required=False,
            allow_null=True,
            help_text=CoreStartWorkflowService._meta.get_field("workflow").help_text,
        )
    }

    class SerializedDict(ServiceDict):
        workflow_id: int

    def get_schema_name(self, service: CoreStartWorkflowService) -> str:
        return f"StartWorkflow{service.id}Schema"

    def generate_schema(
        self,
        service: CoreStartWorkflowService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        properties = {
            "status_code": {
                "type": "integer",
                "title": "Status code",
            },
            "headers": {
                "type": "object",
                "title": "Headers",
                "additionalProperties": {"type": "string"},
            },
            "body": {
                "title": "Body",
            },
            "body_type": {
                "type": "string",
                "title": "Body type",
                "enum": list(RESPONSE_BODY_TYPE.values),
            },
        }
        if allowed_fields is not None:
            properties = {
                name: schema
                for name, schema in properties.items()
                if name in allowed_fields
            }

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Dict[int, int]],
        **kwargs,
    ) -> Any:
        # For callers asking what the mapping makes of an id. The import itself
        # never writes this value: `import_serialized` decides the workflow.
        if prop_name == "workflow_id" and value is not None:
            return id_mapping.get("automation_workflows", {}).get(value, value)

        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Dict[int, int]],
        import_formula: Callable[[str, Dict[str, Any]], str] = None,
        **kwargs,
    ) -> CoreStartWorkflowService:
        """
        Imports the service without a workflow, then decides the workflow once
        the import can name every workflow it created.

        The workflow can live in another application of the same import: a
        builder action starts an automation's workflow, and a workflow can
        start one of another automation. Applications are imported one after
        the other, so at this point `id_mapping["automation_workflows"]` may
        not hold the id yet. An import of several applications runs inside a
        `deferred_callback_context()`, and the decision waits for it to exit,
        by which point every application exists. A copy that stays inside the
        instance, such as a duplicate or a publication, opens no context and
        decides right away: nothing later in that copy can add the mapping.
        """

        exported_workflow_id = serialized_values.get("workflow_id")
        service = super().import_serialized(
            parent,
            {**serialized_values, "workflow_id": None},
            id_mapping,
            import_formula=import_formula,
            **kwargs,
        )
        if exported_workflow_id is None:
            return service

        import_export_config = kwargs.get("import_export_config")

        def decide_workflow():
            service.workflow_id = self.import_workflow_id(
                exported_workflow_id, id_mapping, import_export_config
            )
            service.save(update_fields=["workflow"])

        if is_deferred_callback_context_active():
            register_deferred_callback(decide_workflow)
        else:
            decide_workflow()

        return service

    def import_workflow_id(
        self,
        exported_workflow_id: Any,
        id_mapping: Dict[str, Any],
        import_export_config: Optional[ImportExportConfig],
    ) -> Optional[int]:
        """
        The workflow an imported service may start, or None when it may not
        start the one the export named.

        Ids are one global sequence, so an export written on another
        installation can name an id this installation happens to own. The
        reference is kept only when this import remapped it, or when the data
        never left the instance: a duplicate, a snapshot, a publication. A file
        import and a template install keep neither. A kept workflow must still
        exist, be readable by whoever asked for the copy, belong to the
        workspace imported into when the import names one, and have a trigger
        that starts on demand.

        :param exported_workflow_id: What the export named, which is whatever
            was in the file.
        :param id_mapping: What this import has remapped so far.
        :param import_export_config: What kind of import this is.
        :return: The id to write, or None.
        """

        from baserow.contrib.automation.workflows.exceptions import (
            AutomationWorkflowDoesNotExist,
        )
        from baserow.contrib.automation.workflows.handler import (
            AutomationWorkflowHandler,
        )
        from baserow.contrib.automation.workflows.service import (
            AutomationWorkflowService,
        )

        # Nothing coerces this the way the endpoint's serializer does, so a
        # hand-edited export could key the mapping with a list, or slip a
        # `True` through, which hashes equal to 1.
        if isinstance(exported_workflow_id, bool) or not isinstance(
            exported_workflow_id, int
        ):
            return None

        workflow_mapping = id_mapping.get("automation_workflows", {})
        # `.keys()`, not `in`: a `MirrorDict` answers `in` for every key, and
        # the key view only for what this import actually remapped.
        if exported_workflow_id in workflow_mapping.keys():
            workflow_id = workflow_mapping[exported_workflow_id]
        elif (
            import_export_config is not None
            and not import_export_config.is_template
            and (
                import_export_config.is_duplicate or import_export_config.is_publishing
            )
        ):
            workflow_id = exported_workflow_id
        else:
            return None

        copied_by = import_export_config.copied_by if import_export_config else None
        try:
            if copied_by is None:
                workflow = AutomationWorkflowHandler().get_workflow(workflow_id)
            else:
                workflow = AutomationWorkflowService().get_workflow(
                    copied_by, workflow_id
                )
        except (AutomationWorkflowDoesNotExist, PermissionException):
            return None

        reason = self.unusable_workflow_reason(
            workflow, id_mapping.get("import_workspace_id")
        )
        return None if reason is not None else workflow.id

    def unusable_workflow_reason(
        self, workflow: "AutomationWorkflow", workspace_id: Optional[int]
    ) -> Optional[str]:
        """
        The rule save and import both read: the workflow belongs to the
        workspace the service is configured in, and its trigger can start on
        demand.

        :param workflow: The workflow the caller named.
        :param workspace_id: The workspace the service belongs to, or None when
            the caller cannot name one, which skips that half of the rule.
        :return: The refusal, or None when the workflow may be started.
        """

        if (
            workspace_id is not None
            and workflow.automation.workspace_id != workspace_id
        ):
            return self.WORKFLOW_DOES_NOT_EXIST_ERROR.format(workflow_id=workflow.id)
        if not workflow.can_be_immediately_dispatched():
            return self.TRIGGER_NOT_ON_DEMAND_ERROR
        return None

    def get_workflow_to_start(
        self, user: AbstractUser, workflow_id: int, workspace_id: Optional[int] = None
    ) -> "AutomationWorkflow":
        """
        Resolves the workflow a service may start. Permission is checked before
        anything about the workflow is inspected, and refused the way a missing
        one is, so a refusal never says whether a workflow exists or what kind
        of trigger it has.

        :param user: Who is configuring the service.
        :param workflow_id: The workflow they want to start.
        :param workspace_id: The workspace the service belongs to. The hosts of
            the service pass it, as a user is often in more than one workspace.
        :raises serializers.ValidationError: When the workflow does not exist
            in that workspace or cannot be started on demand.
        :return: The workflow.
        """

        from baserow.contrib.automation.workflows.exceptions import (
            AutomationWorkflowDoesNotExist,
        )
        from baserow.contrib.automation.workflows.service import (
            AutomationWorkflowService,
        )

        try:
            workflow = AutomationWorkflowService().get_workflow(user, workflow_id)
        except (AutomationWorkflowDoesNotExist, PermissionException) as exc:
            raise serializers.ValidationError(
                self.WORKFLOW_DOES_NOT_EXIST_ERROR.format(workflow_id=workflow_id)
            ) from exc

        reason = self.unusable_workflow_reason(workflow, workspace_id)
        if reason is not None:
            raise serializers.ValidationError(reason)
        return workflow

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[CoreStartWorkflowService] = None,
    ) -> Dict[str, Any]:
        values = super().prepare_values(values, user, instance)
        if "workflow_id" not in values:
            return values

        workflow_id = values.pop("workflow_id")
        if workflow_id is None:
            values["workflow"] = None
            return values

        values["workflow"] = self.get_workflow_to_start(user, workflow_id)
        return values

    def export_prepared_values(self, instance: CoreStartWorkflowService):
        values = super().export_prepared_values(instance)
        values["workflow_id"] = (
            values.pop("workflow").id if values["workflow"] else None
        )
        return values

    def dispatch_data(
        self,
        service: CoreStartWorkflowService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        from baserow.contrib.automation.workflows.constants import WorkflowState
        from baserow.contrib.automation.workflows.handler import (
            AutomationWorkflowHandler,
        )

        if service.workflow_id is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "The workflow to start is not configured."
            )

        # A user can be in more than one workspace, and an import can bind
        # a service to a workflow elsewhere, so the run checks what save
        # checks: the workflow belongs to the workspace the service runs in.
        workspace = dispatch_context.workspace
        if (
            workspace is None
            or service.workflow.automation.workspace_id != workspace.id
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                self.WORKFLOW_DOES_NOT_EXIST_ERROR.format(
                    workflow_id=service.workflow_id
                )
            )

        from baserow.contrib.automation.history.constants import HistoryStatusChoices
        from baserow.contrib.automation.history.handler import AutomationHistoryHandler

        published_workflow = AutomationWorkflowHandler().get_published_workflow(
            service.workflow
        )
        if published_workflow is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "The selected workflow must be published before it can be started."
            )

        if published_workflow.state != WorkflowState.LIVE:
            raise ServiceImproperlyConfiguredDispatchException(
                "The selected workflow must be live before it can be started."
            )

        if not published_workflow.can_be_immediately_dispatched():
            raise ServiceImproperlyConfiguredDispatchException(
                self.TRIGGER_NOT_ON_DEMAND_ERROR
            )

        workflow_handler = AutomationWorkflowHandler()
        history_handler = AutomationHistoryHandler()
        trigger_service = published_workflow.get_trigger().service.specific
        should_wait = bool(getattr(trigger_service, "wait_for_response", False))
        response_timeout_seconds = getattr(
            trigger_service, "response_timeout_seconds", 10
        )
        if should_wait:
            history = workflow_handler.async_start_workflow(
                published_workflow,
                triggered_by=dispatch_context.actor,
                defer_scheduling=True,
            )
            if history is None:
                return None
            if history.status != HistoryStatusChoices.STARTED:
                workflow_response = history_handler.get_workflow_history_response(
                    history
                ) or history_handler.ensure_default_response(history)
                return {
                    "status_code": workflow_response.status_code,
                    "headers": workflow_response.headers,
                    "body": workflow_response.body,
                    "body_type": workflow_response.body_type,
                }
            return {
                "_deferred_workflow_id": published_workflow.id,
                "_deferred_history_id": history.id,
                "_deferred_timeout_seconds": response_timeout_seconds,
            }
        else:
            workflow_handler.async_start_workflow(
                published_workflow, triggered_by=dispatch_context.actor
            )

        return None

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        if data and "_deferred_workflow_id" in data:
            return DispatchResult(
                data=None,
                deferred_workflow_id=data["_deferred_workflow_id"],
                deferred_history_id=data["_deferred_history_id"],
                deferred_timeout_seconds=data["_deferred_timeout_seconds"],
            )
        return DispatchResult(data=data)

    def after_dispatch(
        self,
        service: CoreStartWorkflowService,
        dispatch_result: DispatchResult,
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        if (
            dispatch_result.deferred_history_id is None
            or getattr(dispatch_context, "history", None) is not None
        ):
            return dispatch_result

        from baserow.contrib.automation.history.handler import AutomationHistoryHandler
        from baserow.contrib.automation.workflows.tasks import (
            start_workflow_celery_task,
        )

        start_workflow_celery_task.delay(
            dispatch_result.deferred_workflow_id,
            dispatch_result.deferred_history_id,
        )
        history_handler = AutomationHistoryHandler()
        history = history_handler.get_workflow_history(
            dispatch_result.deferred_history_id
        )
        workflow_response = history_handler.wait_for_workflow_response(
            history,
            dispatch_result.deferred_timeout_seconds,
        )
        if workflow_response is None:
            return DispatchResult(
                data={
                    "status_code": 504,
                    "headers": {},
                    "body": None,
                    "body_type": RESPONSE_BODY_TYPE.EMPTY,
                }
            )
        return DispatchResult(
            data={
                "status_code": workflow_response.status_code,
                "headers": workflow_response.headers,
                "body": workflow_response.body,
                "body_type": workflow_response.body_type,
            }
        )

    def requires_autocommit(self, service: CoreStartWorkflowService) -> bool:
        if service.workflow_id is None:
            return False

        from baserow.contrib.automation.workflows.handler import (
            AutomationWorkflowHandler,
        )

        published_workflow = AutomationWorkflowHandler().get_published_workflow(
            service.workflow
        )
        if published_workflow is None:
            return False

        trigger_service = published_workflow.get_trigger().service.specific
        return bool(getattr(trigger_service, "wait_for_response", False))
