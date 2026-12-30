from collections.abc import Mapping
from typing import Any, Dict, Generator, Union

from django.contrib.auth.models import AbstractUser
from django.db.models import Prefetch

from rest_framework import serializers

from baserow.api.services.serializers import (
    PolymorphicServiceSerializer,
    PublicPolymorphicServiceSerializer,
)
from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.elements.element_types import NavigationElementManager
from baserow.contrib.builder.formula_importer import import_formula
from baserow.contrib.builder.workflow_actions.models import (
    AIAgentWorkflowAction,
    CloseModalWorkflowAction,
    CoreCSVFileReaderWorkflowAction,
    CoreHTTPRequestWorkflowAction,
    CoreSMTPEmailWorkflowAction,
    CoreStartWorkflowWorkflowAction,
    GoogleSheetsAppendRowsWorkflowAction,
    GoogleSheetsBatchUpdateValuesWorkflowAction,
    GoogleSheetsClearRangeWorkflowAction,
    GoogleSheetsCreateSpreadsheetWorkflowAction,
    GoogleSheetsCreateWorksheetWorkflowAction,
    GoogleSheetsDeleteRowsWorkflowAction,
    GoogleSheetsDeleteWorksheetWorkflowAction,
    GoogleSheetsInsertRowsWorkflowAction,
    GoogleSheetsRenameWorksheetWorkflowAction,
    GoogleSheetsUpdateRangeWorkflowAction,
    LocalBaserowCreateRowsWorkflowAction,
    LocalBaserowCreateRowWorkflowAction,
    LocalBaserowDeleteRowWorkflowAction,
    LocalBaserowUpdateRowsWorkflowAction,
    LocalBaserowUpdateRowWorkflowAction,
    LogoutWorkflowAction,
    NotificationWorkflowAction,
    OpenPageWorkflowAction,
    RefreshDataSourceWorkflowAction,
    SlackWriteMessageWorkflowAction,
)
from baserow.contrib.builder.workflow_actions.registries import (
    BuilderWorkflowActionType,
)
from baserow.contrib.builder.workflow_actions.types import BuilderWorkflowActionDict
from baserow.contrib.integrations.ai.service_types import AIAgentServiceType
from baserow.contrib.integrations.core.service_types import (
    CoreCSVFileReaderServiceType,
    CoreHTTPRequestServiceType,
    CoreSMTPEmailServiceType,
    CoreStartWorkflowServiceType,
)
from baserow.contrib.integrations.google.service_types import (
    GoogleGmailSendEmailServiceType,
)
from baserow.contrib.integrations.google.sheets_service_types import (
    GoogleSheetsAppendRowsServiceType,
    GoogleSheetsBatchUpdateValuesServiceType,
    GoogleSheetsClearRangeServiceType,
    GoogleSheetsCreateSpreadsheetServiceType,
    GoogleSheetsCreateWorksheetServiceType,
    GoogleSheetsDeleteRowsServiceType,
    GoogleSheetsDeleteWorksheetServiceType,
    GoogleSheetsInsertRowsServiceType,
    GoogleSheetsRenameWorksheetServiceType,
    GoogleSheetsUpdateRangeServiceType,
)
from baserow.contrib.integrations.local_baserow.mixins import (
    UpdateRowRequiresRowIdMixin,
)
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowCreateRowsServiceType,
    LocalBaserowDeleteRowServiceType,
    LocalBaserowUpdateRowsServiceType,
    LocalBaserowUpsertRowServiceType,
)
from baserow.contrib.integrations.slack.service_types import (
    SlackWriteMessageServiceType,
)
from baserow.core.db import specific_queryset
from baserow.core.formula.field import BASEROW_FORMULA_VERSION_INITIAL
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import (
    BASEROW_FORMULA_FORMAT_MARKDOWN,
    BASEROW_FORMULA_FORMAT_PLAIN,
    BASEROW_FORMULA_MODE_SIMPLE,
    BaserowFormulaObject,
)
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.registry import Instance
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.mixins import ServiceBackedTypeMixin
from baserow.core.services.models import Service
from baserow.core.services.registries import service_type_registry
from baserow.core.services.types import DispatchResult
from baserow.core.workflow_actions.models import WorkflowAction

from .models import GoogleGmailSendEmailWorkflowAction


class ActiveDataSourceIdField(serializers.IntegerField):
    """
    Serializes the `data_source_id` of a `RefreshDataSourceWorkflowAction`, but
    returns `None` if the related data source has been trashed.
    """

    def get_attribute(self, instance: Union[RefreshDataSourceWorkflowAction, Mapping]):
        if isinstance(instance, Mapping):
            # `validate_data` returns `serializer.data` for a serializer without
            # an instance, which calls `to_representation` with the validated
            # request body (a dict) rather than a model instance. In that case
            # there is no related data source to inspect, so fall back to the
            # default lookup which supports mappings.
            return super().get_attribute(instance)

        data_source = instance.data_source
        return data_source.id if data_source and not data_source.trashed else None


class NotificationWorkflowActionType(BuilderWorkflowActionType):
    type = "notification"
    model_class = NotificationWorkflowAction
    simple_formula_fields = ["title", "description"]
    serializer_field_names = ["title", "description"]
    serializer_field_overrides = {
        "title": FormulaSerializerField(
            allowed_formats=[
                BASEROW_FORMULA_FORMAT_PLAIN,
                BASEROW_FORMULA_FORMAT_MARKDOWN,
            ],
            help_text="The title of the notification. Must be an formula.",
            required=False,
        ),
        "description": FormulaSerializerField(
            allowed_formats=[
                BASEROW_FORMULA_FORMAT_PLAIN,
                BASEROW_FORMULA_FORMAT_MARKDOWN,
            ],
            help_text="The description of the notification. Must be an formula.",
            required=False,
        ),
    }

    class SerializedDict(BuilderWorkflowActionDict):
        title: BaserowFormulaObject
        description: BaserowFormulaObject

    @property
    def allowed_fields(self):
        return super().allowed_fields + ["title", "description"]

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, BaserowFormulaObject]:
        return {
            "title": BaserowFormulaObject(
                formula="'hello'",
                version=BASEROW_FORMULA_VERSION_INITIAL,
                mode=BASEROW_FORMULA_MODE_SIMPLE,
            ),
            "description": BaserowFormulaObject(
                formula="'there'",
                version=BASEROW_FORMULA_VERSION_INITIAL,
                mode=BASEROW_FORMULA_MODE_SIMPLE,
            ),
        }


class OpenPageWorkflowActionType(BuilderWorkflowActionType):
    type = "open_page"
    model_class = OpenPageWorkflowAction
    simple_formula_fields = NavigationElementManager.simple_formula_fields

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + NavigationElementManager.serializer_field_names
        )

    @property
    def allowed_fields(self):
        return super().allowed_fields + NavigationElementManager.allowed_fields

    @property
    def serializer_field_overrides(self):
        return (
            super().serializer_field_overrides
            | NavigationElementManager().get_serializer_field_overrides()
        )

    class SerializedDict(
        BuilderWorkflowActionDict,
        NavigationElementManager.SerializedDict,
    ): ...

    def get_pytest_params(self, pytest_data_fixture):
        return NavigationElementManager().get_pytest_params(pytest_data_fixture)

    def formula_generator(
        self, workflow_action: WorkflowAction
    ) -> Generator[str | Instance, str, None]:
        """
        Generator that iterates over formulas for the OpenPageWorkflowActionType.

        In addition to formula fields, formulas can also be stored in the
        page_parameters JSON field.
        """

        yield from super().formula_generator(workflow_action)

        for index, page_parameter in enumerate(workflow_action.page_parameters):
            new_formula = yield BaserowFormulaObject.to_formula(
                page_parameter.get("value")
            )
            if new_formula is not None:
                workflow_action.page_parameters[index]["value"] = new_formula
                yield workflow_action

        for index, query_parameter in enumerate(workflow_action.query_parameters or []):
            new_formula = yield BaserowFormulaObject.to_formula(
                query_parameter.get("value")
            )
            if new_formula is not None:
                workflow_action.query_parameters[index]["value"] = new_formula
                yield workflow_action

    def deserialize_property(
        self,
        prop_name,
        value,
        id_mapping: Dict,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ) -> Any:
        return super().deserialize_property(
            prop_name,
            NavigationElementManager().deserialize_property(
                prop_name, value, id_mapping, **kwargs
            ),
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )


class LogoutWorkflowActionType(BuilderWorkflowActionType):
    type = "logout"
    model_class = LogoutWorkflowAction

    class SerializedDict(BuilderWorkflowActionDict): ...

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, Any]:
        return {}


class CloseModalWorkflowActionType(BuilderWorkflowActionType):
    """
    Closes the modal a page has been opened in. It only runs in the browser and
    does nothing when the page isn't displayed in a modal.
    """

    type = "close_modal"
    model_class = CloseModalWorkflowAction

    class SerializedDict(BuilderWorkflowActionDict): ...

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, Any]:
        return {}


class RefreshDataSourceWorkflowActionType(BuilderWorkflowActionType):
    type = "refresh_data_source"
    model_class = RefreshDataSourceWorkflowAction
    serializer_field_names = ["data_source_id"]
    serializer_field_overrides = {
        "data_source_id": ActiveDataSourceIdField(
            allow_null=True,
            default=None,
            required=False,
            help_text="The ID of the Data Source to be refreshed.",
        ),
    }

    class SerializedDict(BuilderWorkflowActionDict):
        data_source_id: int

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, Any]:
        return {}

    @property
    def allowed_fields(self):
        return super().allowed_fields + ["data_source_id"]

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).select_related("data_source")

    def deserialize_property(
        self,
        prop_name,
        value,
        id_mapping: Dict,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ) -> Any:
        data_sources = id_mapping.get("builder_data_sources", {})
        if prop_name == "data_source_id" and value in data_sources:
            return data_sources[value]

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )


class BuilderWorkflowServiceActionType(
    ServiceBackedTypeMixin, BuilderWorkflowActionType
):
    service_type = None  # Must be implemented by subclasses.
    service_field_help_text = (
        "The service which this workflow action is associated with."
    )
    serializer_field_names = ["service"]
    is_server_workflow = True
    serializer_field_overrides = {
        "service": PolymorphicServiceSerializer(
            help_text="The service which this workflow action is associated with."
        )
    }
    request_serializer_field_names = ["service"]

    public_serializer_field_overrides = {
        "service": PublicPolymorphicServiceSerializer(
            help_text="The service which this workflow action is associated with."
        )
    }

    class SerializedDict(BuilderWorkflowActionDict):
        service: Dict

    @property
    def allowed_fields(self):
        return super().allowed_fields + ["service"]

    def export_prepared_values(self, instance: WorkflowAction) -> Dict[str, Any]:
        # Replace the `service` model instance captured by the base implementation
        # with the service's own JSON-serializable prepared values, so a config
        # change can be undone/redone.
        values = super().export_prepared_values(instance)
        service = instance.service.specific
        values["service"] = service.get_type().export_prepared_values(service)
        return values

    def get_pytest_params_serialized(
        self, pytest_params: Dict[str, Any]
    ) -> Dict[str, Any]:
        service_type = service_type_registry.get_by_model(pytest_params["service"])
        return {"service": service_type.export_serialized(pytest_params["service"])}

    def serialize_property(
        self,
        workflow_action: WorkflowAction,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        """
        You can customize the behavior of the serialization of a property with this
        hook.
        """

        if prop_name == "service":
            service = workflow_action.service.specific
            serialized_service = ServiceHandler().export_service(
                service,
                import_export_config=import_export_config,
                files_zip=files_zip,
                storage=storage,
                cache=cache,
            )
            if getattr(import_export_config, "is_publishing", False):
                # The result of a test run is what the editor shows next to
                # the action. A published application only runs the action.
                serialized_service["sample_data"] = None
                serialized_service.pop("sample_data_table_ids", None)
            return serialized_service

        return super().serialize_property(
            workflow_action,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ) -> Any:
        """
        If the workflow action has a relation to a service, this method will
        map the service's new `integration_id` and call `import_service` on
        the serialized service values.

        :param prop_name: the name of the property being transformed.
        :param value: the value of this property.
        :param id_mapping: the id mapping dict.
        :return: the deserialized version for this property.
        """

        if prop_name == "service" and value:
            serialized_service = value
            integration = IntegrationHandler().get_integration_for_import(
                serialized_service.get("integration_id", None),
                id_mapping,
                application_id=kwargs.get("target_builder_id"),
            )

            return ServiceHandler().import_service(
                integration,
                serialized_service,
                id_mapping,
                storage=storage,
                cache=cache,
                files_zip=files_zip,
                import_formula=import_formula,
                import_export_config=kwargs.get("import_export_config"),
            )
        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Union[
            LocalBaserowCreateRowWorkflowAction, LocalBaserowUpdateRowWorkflowAction
        ] = None,
    ):
        """
        Responsible for preparing the service based workflow action. By default,
        the only step is to pass any `service` data into the service.

        :param values: The full workflow action values to prepare.
        :param user: The user on whose behalf the change is made.
        :param instance: A `BuilderWorkflowServiceAction` subclass instance.
        :return: The modified workflow action values, prepared.
        """

        service_type = service_type_registry.get(self.service_type)

        if not instance:
            # If we haven't received a workflow action instance, we're preparing
            # as part of creating a new action. If this happens, we need to create
            # a new upsert row service.
            service = ServiceHandler().create_service(service_type)
        else:
            service = instance.service.specific

        # If we received any service values, prepare them.
        service_values = values.pop("service", None) or {}
        page = values.get("page") or instance.page
        if instance is None:
            service_values = service_type.with_default_integration(
                service_values, user, page.builder
            )
        service_values = service_type.resolve_integration(page.builder, service_values)
        prepared_service_values = service_type.prepare_values(
            service_values, user, service if instance else None
        )

        # Update the service instance with any prepared service values.
        ServiceHandler().update_service(
            service_type, service, **prepared_service_values
        )

        values["service"] = service
        return super().prepare_values(values, user, instance)

    def formula_generator(
        self, workflow_action: WorkflowAction
    ) -> Generator[str | Instance, str, None]:
        """
        This formula generator includes the service formulas.
        """

        yield from super().formula_generator(workflow_action)

        # Now yield from the service
        service = workflow_action.service.specific
        yield from service.get_type().formula_generator(service)

    def enhance_queryset(self, queryset):
        return (
            super()
            .enhance_queryset(queryset)
            .prefetch_related(
                Prefetch(
                    "service",
                    queryset=specific_queryset(
                        Service.objects.all(),
                        per_content_type_queryset_hook=(
                            lambda service, queryset: (
                                service_type_registry.get_by_model(
                                    service
                                ).enhance_queryset(queryset)
                            )
                        ),
                    ),
                )
            )
        )

    def dispatch(
        self, workflow_action: WorkflowAction, dispatch_context: BuilderDispatchContext
    ) -> DispatchResult:
        return ServiceHandler().dispatch_service(
            workflow_action.service.specific,
            dispatch_context,
            application_id=dispatch_context.page.builder_id,
        )


class LocalBaserowWorkflowActionType(BuilderWorkflowServiceActionType):
    pass


class UpsertRowWorkflowActionType(LocalBaserowWorkflowActionType):
    type = "upsert_row"
    service_type = LocalBaserowUpsertRowServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_local_baserow_upsert_row_service()
        return {"service": service}


class CreateRowWorkflowActionType(UpsertRowWorkflowActionType):
    type = "create_row"
    model_class = LocalBaserowCreateRowWorkflowAction


class LocalBaserowCreateRowsWorkflowActionType(LocalBaserowWorkflowActionType):
    type = "local_baserow_create_rows"
    model_class = LocalBaserowCreateRowsWorkflowAction
    service_type = LocalBaserowCreateRowsServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_local_baserow_create_rows_service()
        return {"service": service}


class UpdateRowWorkflowActionType(
    UpdateRowRequiresRowIdMixin, UpsertRowWorkflowActionType
):
    type = "update_row"
    model_class = LocalBaserowUpdateRowWorkflowAction


class LocalBaserowUpdateRowsWorkflowActionType(LocalBaserowWorkflowActionType):
    type = "local_baserow_update_rows"
    model_class = LocalBaserowUpdateRowsWorkflowAction
    service_type = LocalBaserowUpdateRowsServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_local_baserow_update_rows_service()
        return {"service": service}


class DeleteRowWorkflowActionType(LocalBaserowWorkflowActionType):
    type = "delete_row"
    model_class = LocalBaserowDeleteRowWorkflowAction
    service_type = LocalBaserowDeleteRowServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_local_baserow_delete_row_service()
        return {"service": service}


class CoreHttpRequestActionType(BuilderWorkflowServiceActionType):
    type = "http_request"
    model_class = CoreHTTPRequestWorkflowAction
    service_type = CoreHTTPRequestServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_core_http_request_service()
        return {"service": service}


class CoreSMTPEmailActionType(BuilderWorkflowServiceActionType):
    type = "smtp_email"
    model_class = CoreSMTPEmailWorkflowAction
    service_type = CoreSMTPEmailServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_core_smtp_email_service()
        return {"service": service}


class CoreCSVFileReaderActionType(BuilderWorkflowServiceActionType):
    type = "csv_file_reader"
    model_class = CoreCSVFileReaderWorkflowAction
    service_type = CoreCSVFileReaderServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_core_csv_file_reader_service()
        return {"service": service}


class CoreStartWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "start_workflow"
    model_class = CoreStartWorkflowWorkflowAction
    service_type = CoreStartWorkflowServiceType.type

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: CoreStartWorkflowWorkflowAction = None,
    ) -> Dict[str, Any]:
        service_values = values.get("service") or {}
        if service_values.get("workflow_id") is not None:
            page = values.get("page") or (instance.page if instance else None)
            # Resolved here rather than by the service type, whose lookup
            # accepts any workflow the user can read, in any workspace.
            service_values["workflow"] = service_type_registry.get(
                self.service_type
            ).get_workflow_to_start(
                user, service_values.pop("workflow_id"), page.builder.workspace_id
            )
        return super().prepare_values(values, user, instance)

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_core_start_workflow_service()
        return {"service": service}


class AIAgentWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "ai_agent"
    model_class = AIAgentWorkflowAction
    service_type = AIAgentServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_ai_agent_service()
        return {"service": service}


class SlackWriteMessageWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "slack_write_message"
    model_class = SlackWriteMessageWorkflowAction
    service_type = SlackWriteMessageServiceType.type

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, int]:
        service = pytest_data_fixture.create_slack_write_message_service()
        return {"service": service}


class GoogleGmailSendEmailWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_gmail_send_email"
    model_class = GoogleGmailSendEmailWorkflowAction
    service_type = GoogleGmailSendEmailServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleGmailSendEmailServiceType.model_class, integration=None
            )
        }


class GoogleSheetsCreateSpreadsheetWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_create_spreadsheet"
    model_class = GoogleSheetsCreateSpreadsheetWorkflowAction
    service_type = GoogleSheetsCreateSpreadsheetServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsCreateSpreadsheetServiceType.model_class, integration=None
            )
        }


class GoogleSheetsCreateWorksheetWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_create_worksheet"
    model_class = GoogleSheetsCreateWorksheetWorkflowAction
    service_type = GoogleSheetsCreateWorksheetServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsCreateWorksheetServiceType.model_class, integration=None
            )
        }


class GoogleSheetsRenameWorksheetWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_rename_worksheet"
    model_class = GoogleSheetsRenameWorksheetWorkflowAction
    service_type = GoogleSheetsRenameWorksheetServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsRenameWorksheetServiceType.model_class, integration=None
            )
        }


class GoogleSheetsDeleteWorksheetWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_delete_worksheet"
    model_class = GoogleSheetsDeleteWorksheetWorkflowAction
    service_type = GoogleSheetsDeleteWorksheetServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsDeleteWorksheetServiceType.model_class, integration=None
            )
        }


class GoogleSheetsAppendRowsWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_append_rows"
    model_class = GoogleSheetsAppendRowsWorkflowAction
    service_type = GoogleSheetsAppendRowsServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsAppendRowsServiceType.model_class, integration=None
            )
        }


class GoogleSheetsUpdateRangeWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_update_range"
    model_class = GoogleSheetsUpdateRangeWorkflowAction
    service_type = GoogleSheetsUpdateRangeServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsUpdateRangeServiceType.model_class, integration=None
            )
        }


class GoogleSheetsBatchUpdateValuesWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_batch_update_values"
    model_class = GoogleSheetsBatchUpdateValuesWorkflowAction
    service_type = GoogleSheetsBatchUpdateValuesServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsBatchUpdateValuesServiceType.model_class, integration=None
            )
        }


class GoogleSheetsClearRangeWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_clear_range"
    model_class = GoogleSheetsClearRangeWorkflowAction
    service_type = GoogleSheetsClearRangeServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsClearRangeServiceType.model_class, integration=None
            )
        }


class GoogleSheetsInsertRowsWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_insert_rows"
    model_class = GoogleSheetsInsertRowsWorkflowAction
    service_type = GoogleSheetsInsertRowsServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsInsertRowsServiceType.model_class, integration=None
            )
        }


class GoogleSheetsDeleteRowsWorkflowActionType(BuilderWorkflowServiceActionType):
    type = "google_sheets_delete_rows"
    model_class = GoogleSheetsDeleteRowsWorkflowAction
    service_type = GoogleSheetsDeleteRowsServiceType.type

    def get_pytest_params(self, pytest_data_fixture):
        return {
            "service": pytest_data_fixture.create_service(
                GoogleSheetsDeleteRowsServiceType.model_class, integration=None
            )
        }
