from abc import ABC, abstractmethod
from dataclasses import fields
from enum import Enum
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    TypeVar,
)

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import transaction

from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.core.formula import resolve_formula
from baserow.core.formula.exceptions import (
    InvalidFormulaContext,
    InvalidFormulaContextContent,
)
from baserow.core.formula.literals import get_direct_reference_path
from baserow.core.formula.parser.exceptions import BaserowFormulaException
from baserow.core.formula.registries import (
    DataProviderTypeRegistry,
    formula_runtime_function_registry,
)
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW
from baserow.core.formula.validator import ensure_integer
from baserow.core.integrations.mixins import IntegrationConsumerMixin
from baserow.core.models import Workspace
from baserow.core.registries import ImportExportConfig
from baserow.core.registry import (
    APIUrlsInstanceMixin,
    APIUrlsRegistryMixin,
    CustomFieldsInstanceMixin,
    CustomFieldsRegistryMixin,
    EasyImportExportMixin,
    Instance,
    InstanceWithFormulaMixin,
    ModelInstanceMixin,
    ModelRegistryMixin,
    PublicCustomFieldsInstanceMixin,
    Registry,
)
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.serializers import SampleEventSerializer
from baserow.core.services.types import DispatchResult, FormulaToResolve
from baserow.core.services.utils import sanitize_sample_data
from baserow.core.types import Subject
from baserow.core.utils import get_value_at_path

from .exceptions import (
    DispatchException,
    InvalidContextContentDispatchException,
    InvalidContextDispatchException,
    SampleEventUnavailable,
    ServiceImproperlyConfiguredDispatchException,
    ServiceTypeDoesNotExist,
    TriggerServiceNotDispatchable,
    UnexpectedDispatchException,
)
from .models import Service
from .types import ServiceDictSubClass, ServiceSubClass


class DispatchTypes(str, Enum):
    # A `ServiceType` which performs an action.
    ACTION = "action"
    # A `ServiceType` which fetches data.
    DATA = "data"
    # A `ServiceType` which responds to events.
    EVENT = "event"


def _only_references_data(value: Any) -> bool:
    """
    Whether a formula value is one get call on a known data provider, like
    ``get('tool_input.<id>')``. Anything with literal text, or a get on a path
    that isn't data, could hold something private.
    """

    if not isinstance(value, dict) or value.get("mode") == BASEROW_FORMULA_MODE_RAW:
        return False
    path = get_direct_reference_path(value.get("formula") or "")
    return bool(path) and path[0] in DataProviderTypeRegistry.all_types


class ServiceType(
    IntegrationConsumerMixin,
    APIUrlsInstanceMixin,
    InstanceWithFormulaMixin,
    EasyImportExportMixin[ServiceSubClass],
    ModelInstanceMixin[ServiceSubClass],
    PublicCustomFieldsInstanceMixin,
    CustomFieldsInstanceMixin,
    Instance,
    ABC,
):
    """
    A service type describe a specific service of an external integration.
    """

    SerializedDict: Type[ServiceDictSubClass]
    parent_property_name = "integration"
    id_mapping_name = "services"

    default_serializer_field_names = ["sample_data"]

    def export_serialized(
        self,
        instance: ServiceSubClass,
        import_export_config: Optional[ImportExportConfig] = None,
        files_zip=None,
        storage=None,
        cache=None,
    ) -> Dict[str, Any]:
        """Redact sensitive settings and sanitize samples for external exports."""

        serialized = {
            key: self.serialize_property(
                instance,
                key,
                import_export_config=import_export_config,
                files_zip=files_zip,
                storage=storage,
                cache=cache,
            )
            for key in self.get_property_names()
        }
        if serialized.get("sample_data_table_ids") is None:
            # Left out when unknown, which is what services outside the
            # automations always have.
            serialized.pop("sample_data_table_ids", None)
        if getattr(import_export_config, "exclude_sensitive_data", False):
            for prop_name in self.sensitive_fields:
                if prop_name not in serialized:
                    continue
                # A value that only points at data, like an action input or an
                # earlier step, holds nothing of its own and is kept, so the copy
                # still works.
                value = serialized[prop_name]
                if isinstance(value, list):
                    serialized[prop_name] = [
                        (
                            {**row, "value": None}
                            if isinstance(row, dict)
                            and not _only_references_data(row.get("value"))
                            else row
                        )
                        for row in value
                    ]
                elif not _only_references_data(value):
                    serialized[prop_name] = None
        if getattr(import_export_config, "is_user_template", False) or getattr(
            import_export_config, "exclude_sensitive_data", False
        ):
            sample_data = serialized.get("sample_data")
            serialized["sample_data"] = (
                None
                if isinstance(sample_data, dict) and "_error" in sample_data
                else sanitize_sample_data(sample_data)
            )
        return serialized

    # Whether this type's services return a list of records. A type whose services
    # can return either says so per service in `returns_list`.
    _returns_list = False

    # Whether dispatching this service sends to an endpoint it is configured
    # with, such as HTTP, email, Slack or an AI provider. A file reader that
    # downloads something it is not itself configured with is not one of
    # these. Such a dispatch sends outside the savepoint when no transaction
    # is already open, so a slow endpoint does not hold one.
    is_external = False

    # What parent object is responsible for dispatching this `ServiceType`?
    # It could be via a `DataSource`, in which case `DATA` should be
    # chosen, or via a `WorkflowAction`, in which case `ACTION`
    # should be chosen. Multiple dispatch types can be selected if the service is
    # used across modules.
    dispatch_types: List[DispatchTypes] = []

    # By default all service data should be hidden. The serializer mixins are
    # excluded as well because the filterable and sortable mixins add the service
    # `filters`, `filter_groups` and `sortings` in `to_representation`, regardless
    # of the field names.
    public_serializer_field_names = []
    public_serializer_field_overrides = {}
    public_serializer_mixins = []

    def is_deactivated(self, workspace: Workspace) -> bool:
        """Return whether this service type is unavailable in the workspace."""

        return False

    def get_configuration_errors(self, service: ServiceSubClass) -> dict[str, str]:
        """Return statically detectable errors, without resolving or dispatching.

        Consumers can keep incomplete drafts and omit them from execution. Formula
        context references and integration ownership are checked by their caller.
        """

        return {}

    def raise_if_deactivated(self, workspace: Workspace) -> None:
        """Reject use of a deactivated service type when called by its consumer."""

        if self.is_deactivated(workspace):
            raise PermissionDenied("This service type is deactivated.")

    def can_be_dispatched_as(self, dispatch_type: DispatchTypes) -> bool:
        """
        Returns whether this service can be dispatched as the given dispatch type.

        :param dispatch_type: The dispatch type to check.
        :return: If the service can be dispatched as the given type.
        """

        return dispatch_type in self.dispatch_types

    def max_dispatch_seconds(self, service: Service) -> int:
        """
        The longest a dispatch of this service can take before it gives up. A
        caller holding a lock over the dispatch needs it, since a lock that
        expires while the service is still waiting stops protecting anything.

        :param service: The service about to be dispatched.
        :return: The number of seconds, 0 when the service does not wait on
            anything outside this installation.
        """

        return 0

    def get_integration_type(self):
        from baserow.core.integrations.registries import integration_type_registry

        if self.integration_type:
            return integration_type_registry.get(self.integration_type)

        return None

    def get_id_property(self, service: Service) -> str:
        """
        Returns the property name that contains the unique `ID` of a row for this
        service.

        :param service: the instance of the service.
        :return: a string identifying the ID property name.
        """

        # Sane default
        return "id"

    def extract_collection_properties(
        self, service: Service, schema_property: str
    ) -> List[str]:
        """
        Returns the properties of the service's result that a collection element
        repeating over the items of `schema_property` needs, besides the ones its
        formulas use.

        :param service: the instance of the service.
        :param schema_property: the property holding the items.
        :return: the property names.
        """

        return [schema_property]

    def get_name_property(self, service: Service) -> Optional[str]:
        """
        We need the name of the records for some elements (like the record selector).
        This method returns it depending on the service.

        :param service: the instance of the service.
        :return: a string identifying the name property name.
        """

        return None

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[ServiceSubClass] = None,
    ) -> Dict[str, Any]:
        """
        The prepare_values hook gives the possibility to change the provided values
        that just before they are going to be used to create or update the instance. For
        example if an ID is provided, it can be converted to a model instance. Or to
        convert a certain date string to a date object. It's also an opportunity to add
        specific validations.

        :param values: The provided values.
        :param user: The user on whose behalf the change is made.
        :param instance: The current instance if it exists.
        :return: The updated values.
        """

        return self.prepare_integration_values(values)

    def export_prepared_values(self, instance: Service):
        """
        Returns a serializable dict of prepared values for the service attributes.
        This method is the counterpart of `prepare_values`. It is called
        by undo/redo ActionHandler to store the values in a way that could be
        restored later.

        :param instance: The service instance to export values for.
        :return: A dict of prepared values.
        """

        values = {key: getattr(instance, key) for key in self.allowed_fields}
        return values

    def after_create(self, instance: ServiceSubClass, values: Dict):
        """
        This hook is called right after the service has been created.

        :param instance: The created service instance.
        :param values: The values that were passed when creating the service
            metadata.
        """

    def get_table_ids(self, service: ServiceSubClass) -> Set[int]:
        """
        The IDs of the database tables whose data the service reads or writes, and
        so whose fields its schema and sample data show. A type that works on
        tables overrides it, so what shows a table's data can ask which tables a
        service uses without knowing the type.

        :param service: The specific service.
        """

        return set()

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Dict[int, int]],
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ) -> Any:
        if prop_name == "sample_data_table_ids" and value is not None:
            # The tables the sample was built from, as they are after the import.
            # A table the import doesn't hold keeps its ID: the sample stays
            # hidden from whoever may not see that table.
            tables = id_mapping.get("database_tables", {})
            return [tables.get(table_id, table_id) for table_id in value]

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

    def outdates_sample_data(self, changes: Dict[str, Tuple]) -> bool:
        """
        Whether an update making the given changes leaves the service's sample
        data describing something else than what the service now returns. The
        sample data of such a service is cleared, so the service has to be
        tested again before its sample data is used.

        :param changes: The changes made to the service, as passed to
            `after_update`.
        :return: True when the sample data must be cleared.
        """

        return False

    def after_update(
        self,
        instance: ServiceSubClass,
        values: Dict,
        changes: Dict[str, Tuple],
    ):
        """
        This hook is called right after the service has been updated.

        :param instance: The updated service instance.
        :param values: The values that were passed when creating the service
            metadata.
        :param changes: A dictionary containing all changes which were made to the
            service prior to `after_update` being called.
        """

    def before_delete(self, instance: ServiceSubClass):
        """
        This hook is called just before the service will be deleted.

        :param instance: The to be deleted service instance.
        """

    def get_context_data(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ):
        """
        Return the context data for this service.

        This can be overridden by child classes to provide extra context data,
        to complement this service results.

        :param service: The service we want the context data for.
        :param allowed_fields: The properties which are allowed to be included.
        """

        return None

    def get_context_option_names(self, service: ServiceSubClass) -> set[str]:
        """
        Return the context data entries that list selectable values of the
        service's source, like the select options of table fields, rather than
        describe the service's own result. Surfaces that publish context data can
        then expose only the entries something explicitly references.

        :param service: The service we want the option entry names for.
        :return: The names of the context data entries holding options.
        """

        return set()

    def get_public_context_data(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ):
        """
        Return the context data of this service for anonymous visitors, for
        example of a publicly shared dashboard or a published application. It
        defaults to the regular context data, service types whose context data
        includes something visitors must not see, like the configuration of a
        field, override it.

        :param service: The service we want the public context data for.
        :param allowed_fields: The properties which are allowed to be included.
        """

        return self.get_context_data(service, allowed_fields=allowed_fields)

    def get_sample_data(
        self, service: ServiceSubClass, dispatch_context: DispatchContext
    ) -> Optional[Dict[Any, Any]]:
        """Return the usable sample data for this service, if any."""

        sample_data = service.sample_data

        # A failed simulated dispatch stores an `{"_error": ...}` sentinel so
        # the frontend can display the failure. It doesn't hold `DispatchResult`
        # fields, so it can't be replayed and counts as no sample data.
        if sample_data is not None and "_error" in sample_data:
            return None

        return sample_data

    def get_context_data_schema(self, service: ServiceSubClass):
        """Return the schema for the context data."""

        return None

    integration_is_optional: bool = False
    """
    Whether the service works without an integration of `integration_type`,
    which then only adds to what it does, such as the key of an API.
    """

    def requires_integration(self, service: ServiceSubClass) -> bool:
        """
        Whether this service needs an integration to be dispatched.

        :param service: The service in question.
        """

        return self.integration_type is not None and not self.integration_is_optional

    def formulas_to_resolve(self, service: ServiceSubClass) -> list[FormulaToResolve]:
        return []

    def should_resolve_service_formula(
        self,
        service: ServiceSubClass,
        formula: FormulaToResolve,
        resolved_values: Dict[str, Any],
    ) -> bool:
        """
        Return whether the formula should be resolved given earlier resolved values.

        Formulas are evaluated in the order returned by `formulas_to_resolve`, so a
        service type can use this hook to skip a later formula based on an earlier
        result.
        """

        return True

    def _get_validation_details(self, error):
        detail = error.detail

        if isinstance(detail, str):
            return detail
        elif isinstance(detail, list):
            return str(detail[0]) if detail else ""
        elif isinstance(detail, dict):
            for field, errors in detail.items():
                if isinstance(errors, list) and errors:
                    return str(errors[0])
                else:
                    return str(errors)
        return str(detail)

    def resolve_service_formulas(
        self,
        service: ServiceSubClass,
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Responsible for resolving any formulas in the service's fields, and then
        performing a validation step prior to `ServiceType.dispatch_data` is executed.

        :param service: The service instance we want to use.
        :param dispatch_context: The runtime_formula_context instance used to
            resolve formulas (if any).
        :return: Any
        """

        resolved_values = {}
        for formula in self.formulas_to_resolve(service):
            if not self.should_resolve_service_formula(
                service, formula, resolved_values
            ):
                continue

            key, formula_ctx, ensurer, label = formula
            try:
                resolved_values[key] = ensurer(
                    resolve_formula(
                        formula_ctx,
                        formula_runtime_function_registry,
                        dispatch_context.clone(),
                    )
                )
            except InvalidFormulaContext as e:
                raise InvalidContextDispatchException(str(e)) from e
            except InvalidFormulaContextContent as e:
                message = f"Value error for {label}: {str(e)}"
                raise InvalidContextContentDispatchException(message) from e
            except ValidationError as e:
                message = f"Value error for {label}: {e.message}"
                raise InvalidContextContentDispatchException(message) from e
            except BaserowFormulaException as e:
                message = f"Error in formula for {label}: {str(e)}"
                raise ServiceImproperlyConfiguredDispatchException(message) from e
            except (DispatchException, SoftTimeLimitExceeded, TimeLimitExceeded):
                raise
            except Exception as e:
                logger.exception(f"Unexpected error for {label}")
                message = f"Unknown error in formula for {label}: {str(e)}"
                raise UnexpectedDispatchException(message) from e

        return resolved_values

    def prepare_value_path(self, service: Service, path: List[str]):
        """
        Allow to change the path inside a service before it's used.
        """

        return path

    def get_result_value(self, service: Service, result: Any, path: List[str]) -> Any:
        """
        Read a value from a result of the service, a dispatch result or an event
        payload. A list service keeps its rows under `results`, so the first path
        part is the row index and `prepare_value_path` maps the rest.

        :param service: The service that produced the result.
        :param result: The result to read from.
        :param path: The path inside the result.
        :return: The value at the path, or None when there is none.
        """

        if self.returns_list(service):
            result = result["results"]
            if len(path) >= 2:
                path = [path[0], *self.prepare_value_path(service, path[1:])]
        else:
            path = self.prepare_value_path(service, path)
        return get_value_at_path(result, path)

    def is_filtered(self, service: Service, dispatch_context: DispatchContext) -> bool:
        """Report whether this service's dispatched result is restricted by filters."""
        return False

    def dispatch_transform(
        self,
        data: Any,
    ) -> DispatchResult:
        """
        Responsible for taking the `dispatch_data` result and transforming its value
        for API consumer's consumption.

        :param data: The `dispatch_data` result.
        :return: The transformed `dispatch_transform` result.
        """

    def dispatch_data(
        self,
        service: ServiceSubClass,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        """
        Responsible for executing the service's principle task.

        :param service: The service instance to dispatch with.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: The context used for the dispatch.
        :return: The service `dispatch_data` result if any.
        """

    def _dispatch_and_transform(
        self,
        service: ServiceSubClass,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        """
        Runs `dispatch_data` and `dispatch_transform` together. `dispatch`
        calls this from either side of its savepoint, so the pairing is
        written once rather than once per side.
        """

        data = self.dispatch_data(service, resolved_values, dispatch_context)
        return self.dispatch_transform(data)

    def before_dispatch(
        self,
        service: ServiceSubClass,
        dispatch_context: DispatchContext,
    ) -> None:
        """Hook called immediately before a service executes."""

    def after_dispatch(
        self,
        service: ServiceSubClass,
        dispatch_result: DispatchResult,
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        """Finalizes a dispatch after its database savepoint has committed."""

        return dispatch_result

    def requires_autocommit(self, service: ServiceSubClass) -> bool:
        """
        Returns whether dispatch must run without an enclosing transaction.

        This is needed by services that commit work before waiting for another
        process to observe it.
        """

        return False

    def dispatch(
        self,
        service: ServiceSubClass,
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        """
        Responsible for calling `dispatch_data` and `dispatch_transform` to execute
        the service's task, and generating the dispatch's response, respectively.

        :param service: The service instance to dispatch with.
        :param dispatch_context: The context used for the dispatch.
        :return: The service dispatch result if any.
        """

        # If simulated, try to return existing sample data
        if (
            dispatch_context.use_sample_data
            and (
                dispatch_context.update_sample_data_for is None
                or service not in dispatch_context.update_sample_data_for
            )
            and (sample_data := self.get_sample_data(service, dispatch_context))
            is not None
        ):
            return DispatchResult(**sample_data)

        self.before_dispatch(service, dispatch_context)

        # Formula resolution always runs inside this savepoint. `dispatch_data`
        # and `dispatch_transform` run inside it too, unless the service is
        # external and the dispatch context says its caller sends outside a
        # transaction, in which case they run after the savepoint instead. A
        # database error inside must not break the caller's transaction
        # (#5621), so only this savepoint rolls back and the caller (and the
        # sample data error save below) can still issue queries. An external
        # call that runs outside must not hold a transaction open for its
        # network wait; a context whose caller already wraps dispatch in a
        # transaction of its own opts out, since leaving the savepoint there
        # gains nothing. Sending outside commits formula resolution before the
        # request goes out, so it relies on the data providers of such a
        # context only reading: one that wrote would keep its writes when the
        # request fails.
        sends_outside = (
            self.is_external
            and dispatch_context.sends_external_calls_outside_transaction
        )
        try:
            with transaction.atomic():
                resolved_values = (dispatch_context.resolved_values or {}).get(
                    service.id
                )
                if resolved_values is None:
                    resolved_values = self.resolve_service_formulas(
                        service, dispatch_context
                    )
                if not sends_outside:
                    serialized_data = self._dispatch_and_transform(
                        service, resolved_values, dispatch_context
                    )
            if sends_outside:
                serialized_data = self._dispatch_and_transform(
                    service, resolved_values, dispatch_context
                )
        except Exception as e:
            if (
                dispatch_context.use_sample_data
                and not dispatch_context.keep_sample_data_on_error
                and (
                    dispatch_context.update_sample_data_for is None
                    or service in dispatch_context.update_sample_data_for
                )
            ):
                service.sample_data = {"_error": str(e)}
                service.sample_data_table_ids = (
                    dispatch_context.get_sample_data_table_ids(service)
                )
                service.save()
            raise
        else:
            serialized_data = self.after_dispatch(
                service, serialized_data, dispatch_context
            )
            if dispatch_context.use_sample_data and (
                dispatch_context.update_sample_data_for is None
                or service in dispatch_context.update_sample_data_for
            ):
                sample_data = {}
                for field in fields(serialized_data):
                    if field.metadata.get("exclude_from_sample_data"):
                        continue
                    value = getattr(serialized_data, field.name)
                    sample_data[field.name] = value

                # The save gets a savepoint of its own, for the same reason as
                # the dispatch above: should the database reject the sample
                # data (PostgreSQL refuses a NUL character in a json column,
                # for one), the caller's transaction must stay usable so it can
                # record the failure, and the sentinel is stored the same way
                # it is for a failed dispatch, unless the context asks to keep
                # the sample data the service already had.
                previous_sample_data = service.sample_data
                previous_table_ids = service.sample_data_table_ids
                service.sample_data = sample_data
                service.sample_data_table_ids = (
                    dispatch_context.get_sample_data_table_ids(service)
                )
                try:
                    with transaction.atomic():
                        service.save()
                except Exception as e:
                    if dispatch_context.keep_sample_data_on_error:
                        service.sample_data = previous_sample_data
                        service.sample_data_table_ids = previous_table_ids
                    else:
                        service.sample_data = {"_error": str(e)}
                        service.save()
                    raise
            return serialized_data

    def resume_dispatch(
        self,
        service: ServiceSubClass,
        state: dict,
        dispatch_context: DispatchContext,
    ) -> DispatchResult:
        """
        Finishes a dispatch that returned a `PendingDispatch`. The consumer that
        suspended the dispatch calls this once the wait is over, with the `state`
        the service stored on the pending result. Returns the final result,
        exactly as `dispatch()` would have.

        :param service: The service instance whose dispatch is resumed.
        :param state: The state the service stored when it suspended.
        :param dispatch_context: The context used for the dispatch.
        :raises NotImplementedError: If the service type never suspends.
        :return: The final dispatch result.
        """

        raise NotImplementedError(
            f"The {self.type} service type returned a pending dispatch but does "
            "not implement resume_dispatch()."
        )

    def remove_unused_field_names(
        self,
        row: Dict[str, Any],
        field_names: List[str],
    ) -> Dict[str, Any]:
        """
        Given a row dictionary, return a version of it that only contains keys
        existing in the field_names list.
        """

        return {key: value for key, value in row.items() if key in field_names}

    def sanitize_result(self, service, result, allowed_field_names):
        """
        Remove the non public fields from the result.
        """

        # A no-body result (e.g. a 204 from a deletion) has nothing to sanitize.
        if result is None:
            return None

        if self.returns_list(service):
            return {
                **result,
                "results": [
                    self.remove_unused_field_names(row, allowed_field_names)
                    for row in result["results"]
                ],
            }
        else:
            return self.remove_unused_field_names(result, allowed_field_names)

    def returns_list(self, service: Service) -> bool:
        """
        Whether the given service returns a list of records. By default it's the
        same for all the services of this type.

        :param service: The specific service.
        :return: True if the service returns a list of records.
        """

        return self._returns_list

    def get_schema_name(self, service: Service) -> str:
        """
        The default schema name added to the `title` in a JSON Schema object.

        :param service: The service we want to generate a schema `title` with.
        :return: A string.
        """

        return f"Service{service.id}Schema"

    def generate_schema(
        self, service: Service, allowed_fields: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Responsible for generating the full JSON Schema response. Must be
        overridden by child classes so that the can return their service's
        schema.

        :param service: The service we want to generate a schema for.
        :param allowed_fields: A list of fields that are allowed to be included in the
            schema.
        :return: None, or a dictionary representing the schema.
        """

        return None

    def generate_public_schema(
        self, service: Service, allowed_fields: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        """
        The JSON Schema of this service for anonymous visitors, for example of a
        publicly shared dashboard or a published application. It defaults to the
        regular schema, service types whose schema embeds something visitors must
        not see override it.

        :param service: The service we want to generate the public schema for.
        :param allowed_fields: A list of fields that are allowed to be included in the
            schema.
        :return: None, or a dictionary representing the schema.
        """

        return self.generate_schema(service, allowed_fields=allowed_fields)

    def enhance_queryset(self, queryset):
        """
        Allow to enhance the queryset when querying the service mainly to improve
        performances.
        """

        return queryset

    def import_path(self, path, id_mapping, **kwargs):
        """
        Allows to hook into the path import resolution.

        If not implemented, returns the path as it is.
        """

        return path

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Allows to hook into the context path import resolution.

        If not implemented, returns the path as it is.
        """

        return path

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Dict[int, int]],
        import_formula: Callable[[str, Dict[str, Any]], str] = None,
        **kwargs,
    ):
        created_instance = super().import_serialized(
            parent,
            serialized_values,
            id_mapping,
            import_formula=import_formula,
            **kwargs,
        )

        if import_formula is not None:
            updated_models = self.import_formulas(
                created_instance, id_mapping, import_formula, **kwargs
            )

            [m.save() for m in updated_models]

        return created_instance

    def extract_properties(
        self, service: Service, path: List[str], **kwargs
    ) -> List[str]:
        if path:
            return [path[0]]

        return []

    def import_property_name(
        self, property_name: str, id_mapping: Dict[str, Any]
    ) -> Optional[str]:
        """
        Allows to hook into the property name import resolution.

        If not implemented, returns the property name as it is.
        """

        return property_name

    def get_edges(self, service: Service) -> Dict[str, Dict[str, str]]:
        return {"": {"label": ""}}


ServiceTypeSubClass = TypeVar("ServiceTypeSubClass", bound=ServiceType)


class ListServiceTypeMixin:
    """A mixin for services that return lists."""

    _returns_list = True

    def prepare_record_ids(self, record_ids: List[Any]) -> List[int]:
        """
        Convert record selector values into the type used by this service as row IDs.
        Regular Baserow row services use integer row IDs. Services with synthetic or
        external row identifiers can override this hook.
        """

        try:
            prepared_record_ids = [
                ensure_integer(record_id) for record_id in record_ids
            ]
        except ValidationError as exc:
            raise DRFValidationError(
                {"record_ids": ["The provided record ids are not valid."]}
            ) from exc

        return prepared_record_ids

    def get_record_names(
        self,
        service: Service,
        record_ids: List[int],
        dispatch_context: DispatchContext,
    ) -> Dict[str, str]:
        """
        Return the record name associated with each one of the provided record ids.

        By default, the record id itself is used as the display name. Services
        that can resolve richer names, like local Baserow row services, can
        override this.

        :param service: The available service to use.
        :param record_ids: The list containing the record identifiers.
        :param dispatch_context: The context used for the dispatch.
        :return: A dictionary mapping each record to its name.
        """
        return {record_id: str(record_id) for record_id in record_ids}

    @abstractmethod
    def get_max_result_limit(self, service: Service):
        """
        The maximum number of records this service is able to return.
        Is the maximum is `None`, then it's unlimited.
        """

    @abstractmethod
    def get_default_result_limit(self, service: Service):
        """
        The default number of records this service will return,
        unless instructed otherwise by a user.
        """


class TriggerServiceTypeMixin(ABC):
    # The service is always dispatched by an event.
    dispatch_types = [DispatchTypes.EVENT]
    # A busy consumer may skip an event unless a type says each of its events counts.
    events_can_be_skipped = True
    # Validates the `sample` that `get_sample_event_payload` receives.
    sample_event_serializer_class: Type[serializers.Serializer] = SampleEventSerializer

    @property
    def listeners(self) -> List[Callable]:
        """
        The callables notified when this trigger type's event occurs, in
        subscription order. One list per service type instance.

        :return: The listeners subscribed through `start_listening`.
        """

        if not hasattr(self, "_listeners"):
            self._listeners: List[Callable] = []
        return self._listeners

    def can_be_immediately_dispatched(self, service: Service):
        """
        Whether this trigger can be dispatched immediately without waiting for an
        external event.

        The given service can be a base `Service` instance instead of the
        specific one, so implementations must not rely on fields of the specific
        model and should ideally return a constant.
        """

        return False

    def get_timezone_name(self, service: Service) -> Optional[str]:
        """
        The timezone the service is configured in, for consumers that show the
        moment it fired in the user's local time.

        :param service: The specific trigger service.
        :return: The IANA timezone name, or `None` when the type has none.
        """

        return None

    def can_subject_read(
        self, service: Service, subject: Subject | None, workspace: Workspace
    ) -> bool:
        """
        Whether a subject may read what the service's events carry, for consumers
        that receive them on its behalf. The default suits events that carry no
        workspace data, like a schedule's tick.

        :param service: The specific trigger service.
        :param subject: The subject the consumer acts as, or None for none.
        :param workspace: The workspace the consumer acts in.
        :return: Whether the subject may receive the service's events.
        """

        return True

    def get_form_choices(
        self, subject: Subject | None, workspace: Workspace
    ) -> dict | None:
        """
        What the service's form may choose from when a consumer configures it for
        a subject, such as the tables the subject can read. Only data the server
        must decide belongs here, named like the API; values a host already knows
        reach the form through the host.

        :param subject: The subject the consumer acts as, or None for none.
        :param workspace: The workspace the consumer acts in.
        :return: The choices by name, which hosts pass to the form as the props of
            the same name, or None when it needs nothing.
        """

        return None

    def get_event_source_id(self, service: Service) -> int | None:
        """
        :param service: The specific trigger service.
        :return: The id of what the service watches, so a queued event can tell
            whether its service still watches the same source, or None.
        """

        return None

    def matches_event(
        self, service: Service, subject: Subject | None, payload: dict
    ) -> bool:
        """Whether the event matches the trigger's settings for its acting subject."""
        return True

    def split_event_payload(
        self, service: Service, event_payload: dict[str, Any], size: int
    ) -> list[dict[str, Any]]:
        """
        Split one event's payload into payloads of at most ``size`` records, for
        consumers that handle a list event in parts. A payload that isn't a list
        stays whole, and the given payload is never changed, so every listener
        still receives the event as it happened.

        :param service: The specific trigger service the event fired.
        :param event_payload: The payload the service produced for the event.
        :param size: The most records one part holds, raised to 1 when smaller.
        :return: The parts in order, or the payload alone when it isn't a list or
            holds no record.
        """

        if not self.returns_list(service):
            return [event_payload]
        records = event_payload["results"]
        size = max(size, 1)
        return [
            {**event_payload, "results": records[start : start + size]}
            for start in range(0, len(records), size)
        ] or [event_payload]

    def get_event_context(
        self, service: Service, event_payload: dict[str, Any]
    ) -> dict[str, Any]:
        """
        The values that describe one event next to its payload, for consumers
        that show them with it: how many records a list payload holds.

        :param service: The specific trigger service the event fired.
        :param event_payload: The payload, or one part of it.
        :return: The values by name: ``count`` for a list payload, none otherwise.
        """

        if not self.returns_list(service):
            return {}
        return {"count": len(event_payload["results"])}

    def check_sample_source(self, service: Service) -> None:
        """
        Check that what the service watches is there, so consumers can tell it's
        gone from a person who may not read it. The default suits types that watch
        nothing.

        :param service: The specific trigger service.
        :raises SampleEventUnavailable: When what it watches isn't set or is
            trashed.
        """

    def get_sample_event_payload(
        self,
        service: Service,
        sample: dict[str, Any],
        user: AbstractUser,
        subject: Subject | None,
    ) -> dict[str, Any]:
        """
        Build the payload of an event that didn't happen, for consumers that try
        a trigger out. It has the shape of a real event of the type, and changes
        nothing. It checks no permissions, so the caller must first check that
        `user` and `subject` may read what the service watches.

        :param service: The specific trigger service.
        :param sample: Values `sample_event_serializer_class` validated.
        :param user: The person trying the trigger out.
        :param subject: The subject the consumer acts as, or None for none.
        :raises SampleEventUnavailable: When there is nothing to make one from.
        :return: The payload.
        """

        raise SampleEventUnavailable("This trigger type can't be tried out.")

    def dispatch_data(
        self,
        service: Service,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ):
        # By default a trigger uses the data from the dispatch context event_payload
        if dispatch_context.event_payload is not None:
            return dispatch_context.event_payload

        raise TriggerServiceNotDispatchable()

    def dispatch_transform(self, data):
        return DispatchResult(data=data)

    def start_listening(self, listener: Callable) -> None:
        """
        Subscribes a listener to this trigger type's events. The type connects to
        its event source (a Django signal, the Celery beat, ...) only when the
        first listener subscribes, so nothing is received while nobody consumes.

        :param listener: Called as `listener(services, event_payload, user=...,
            isolate_failures=...)` when the event occurs. It may return a list of
            results, which `TriggerServiceTypeMixin.on_event` concatenates across
            listeners.
        """

        if listener in self.listeners:
            return

        self.listeners.append(listener)
        if len(self.listeners) == 1:
            self.connect()

    def stop_listening(self, listener: Callable) -> None:
        """
        Unsubscribes a listener. The type disconnects from its event source when
        the last listener leaves. Unknown listeners are ignored.

        :param listener: The callable given to `start_listening`.
        """

        if listener not in self.listeners:
            return

        self.listeners.remove(listener)
        if not self.listeners:
            self.disconnect()

    def connect(self) -> None:
        """
        Starts receiving the events this trigger type reacts to. Called when the
        first listener subscribes. Types without an event source of their own
        (e.g. the HTTP trigger, called by its view) keep this no-op.
        """

    def disconnect(self) -> None:
        """
        Stops receiving events. Called when the last listener unsubscribes.
        """

    def arm(self, service: Service) -> None:
        """
        Makes the service receive real events from now on. Types whose services
        are always live keep this no-op.

        :param service: The specific trigger service to arm.
        """

    def on_event(
        self,
        services: Iterable[Service],
        event_payload: Dict | Callable | None = None,
        user: Optional[AbstractUser] = None,
        isolate_failures: bool = False,
    ) -> List:
        """
        Notifies every listener that an event occurred for the given services.

        :param services: The services the event applies to. Iterated once, so a
            queryset or iterator is safe to pass.
        :param event_payload: The event payload, or a callable returning the
            payload for a given service.
        :param user: The user who caused the event, if any.
        :param isolate_failures: Whether a listener should roll back and skip a
            consumer that fails to start instead of raising.
        :return: The concatenated results of every listener; `[]` when none has
            anything to report.
        """

        services = list(services)
        if not services:
            return []
        results: List = []
        for listener in self.listeners:
            result = listener(
                services, event_payload, user=user, isolate_failures=isolate_failures
            )
            if result is not None:
                results.extend(result)
        return results

    def after_register(self) -> None:
        """
        Subscribes the listeners already added to `service_type_registry`, so a
        trigger type registered after a consumer (a plugin, a later app) still
        notifies it. `Registry.register` calls this hook, which is the one place
        every registration passes through.
        """

        super().after_register()
        for listener in service_type_registry.trigger_listeners:
            self.start_listening(listener)


class ServiceTypeRegistry(
    APIUrlsRegistryMixin,
    ModelRegistryMixin[ServiceSubClass, ServiceTypeSubClass],
    Registry[ServiceTypeSubClass],
    CustomFieldsRegistryMixin,
):
    """
    Contains the registered service types.
    """

    name = "integration_service"
    does_not_exist_exception_class = ServiceTypeDoesNotExist

    def __init__(self) -> None:
        super().__init__()
        self.trigger_listeners: list[Callable] = []

    def _trigger_service_types(self) -> list[TriggerServiceTypeMixin]:
        """
        :return: The registered service types that respond to events.
        """

        return [
            service_type
            for service_type in self.get_all()
            if isinstance(service_type, TriggerServiceTypeMixin)
        ]

    def add_trigger_listener(self, listener: Callable) -> None:
        """
        Subscribes `listener` to every trigger service type, the ones registered
        now and the ones registered later, so a consumer without node types can
        react to every trigger event.

        :param listener: Called like the listeners of
            `TriggerServiceTypeMixin.start_listening`; must return a list.
        """

        if listener not in self.trigger_listeners:
            self.trigger_listeners.append(listener)
        for service_type in self._trigger_service_types():
            service_type.start_listening(listener)

    def remove_trigger_listener(self, listener: Callable) -> None:
        """
        Unsubscribes `listener` from every trigger service type and stops
        subscribing it to the ones registered later.

        :param listener: The listener given to `add_trigger_listener`.
        """

        if listener in self.trigger_listeners:
            self.trigger_listeners.remove(listener)
        for service_type in self._trigger_service_types():
            service_type.stop_listening(listener)


service_type_registry: ServiceTypeRegistry = ServiceTypeRegistry()
