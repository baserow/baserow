from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    Generator,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
)

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import FieldDoesNotExist as DjangoFieldDoesNotExist
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.dispatch import Signal
from django.utils.translation import gettext as _

from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.database.api.fields.serializers import (
    FieldSerializer,
    serialize_public_field,
)
from baserow.contrib.database.api.rows.serializers import (
    RowSerializer,
    get_row_serializer_class,
)
from baserow.contrib.database.api.utils import extract_field_ids_from_list
from baserow.contrib.database.fields.exceptions import (
    FieldDataConstraintException,
    IncompatibleField,
)
from baserow.contrib.database.fields.field_types import (
    CreatedByFieldType,
    LastModifiedByFieldType,
    LinkRowFieldType,
    MultipleCollaboratorsFieldType,
)
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.fields.operations import WriteFieldValuesOperationType
from baserow.contrib.database.fields.registries import (
    field_aggregation_registry,
    field_type_registry,
)
from baserow.contrib.database.fields.utils import get_field_id_from_field_key
from baserow.contrib.database.rows.actions import (
    CreateRowsActionType,
    DeleteRowsActionType,
    UpdateRowsActionType,
)
from baserow.contrib.database.rows.exceptions import (
    CannotCreateRowsInTable,
    CannotDeleteRowsInTable,
    CannotReadLinkedTable,
    RowDoesNotExist,
    RowIdsNotUnique,
)
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.rows.signals import (
    rows_created,
    rows_deleted,
    rows_updated,
)
from baserow.contrib.database.table.exceptions import TableDoesNotExist
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.table.operations import ListRowsDatabaseTableOperationType
from baserow.contrib.database.table.service import TableService
from baserow.contrib.database.views.exceptions import (
    AggregationTypeDoesNotExist,
    ViewDoesNotExist,
)
from baserow.contrib.database.views.models import DEFAULT_SORT_TYPE_KEY
from baserow.contrib.database.views.registries import view_ownership_type_registry
from baserow.contrib.database.views.service import ViewService
from baserow.contrib.database.views.view_aggregations import (
    DistributionViewAggregationType,
)
from baserow.contrib.integrations.api.local_baserow.serializers import (
    LocalBaserowDatabaseSerializer,
)
from baserow.contrib.integrations.local_baserow.api.serializers import (
    LocalBaserowRowsSampleEventSerializer,
    LocalBaserowTableServiceFieldMappingSerializer,
)
from baserow.contrib.integrations.local_baserow.integration_types import (
    LocalBaserowIntegrationType,
)
from baserow.contrib.integrations.local_baserow.mixins import (
    LocalBaserowTableServiceFilterableMixin,
    LocalBaserowTableServiceSearchableMixin,
    LocalBaserowTableServiceSortableMixin,
    LocalBaserowTableServiceSpecificRowMixin,
    import_refinement_field_id,
)
from baserow.contrib.integrations.local_baserow.models import (
    LocalBaserowAggregateRows,
    LocalBaserowCreateRows,
    LocalBaserowDeleteRow,
    LocalBaserowFieldsUpdated,
    LocalBaserowGetRow,
    LocalBaserowListRows,
    LocalBaserowRowsCreated,
    LocalBaserowRowsDeleted,
    LocalBaserowRowsUpdated,
    LocalBaserowTableService,
    LocalBaserowTableServiceFieldMapping,
    LocalBaserowUpdateRows,
    LocalBaserowUpsertRow,
    Service,
)
from baserow.contrib.integrations.local_baserow.types import FieldMappingValues
from baserow.contrib.integrations.local_baserow.utils import (
    guess_cast_function_from_response_serializer_field,
    guess_json_type_from_response_serializer_field,
)
from baserow.core.action.context import set_action_source
from baserow.core.action.handler import is_replaying_action
from baserow.core.cache import global_cache, local_cache
from baserow.core.db import specific_queryset
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.formula.validator import (
    ensure_array,
    ensure_deserialized_json,
    ensure_object,
)
from baserow.core.handler import CoreHandler
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.models import Integration
from baserow.core.models import Workspace
from baserow.core.registries import subject_type_registry
from baserow.core.registry import Instance
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.exceptions import (
    DoesNotExist,
    InvalidContextContentDispatchException,
    PermissionDeniedDispatchException,
    SampleEventUnavailable,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import (
    DispatchTypes,
    ListServiceTypeMixin,
    ServiceType,
    TriggerServiceTypeMixin,
)
from baserow.core.services.types import (
    DispatchResult,
    FormulaToResolve,
    ServiceDict,
    ServiceSubClass,
)
from baserow.core.trash.handler import TrashHandler
from baserow.core.types import PermissionCheck, Subject
from baserow.core.user.identity import is_identity

if TYPE_CHECKING:
    from baserow.contrib.database.table.models import GeneratedTableModel, Table


SCHEMA_CACHE_TTL = 60 * 60  # 1 hour


def linked_table_not_readable_dispatch_exception(
    exc: CannotReadLinkedTable,
) -> ServiceImproperlyConfiguredDispatchException:
    """
    Returns the dispatch exception for a write that links rows of a table the acting
    user can't read, so the editor can see which table needs read access.
    """

    return ServiceImproperlyConfiguredDispatchException(
        f"The rows can't be linked because the user of this action doesn't have "
        f"read access to the linked table {exc.table_id}."
    )


class LocalBaserowServiceType(ServiceType):
    """
    The `ServiceType` for all `LocalBaserow` integration services.
    """

    integration_type = LocalBaserowIntegrationType.type

    def get_acting_user(
        self, service: ServiceSubClass, dispatch_context: DispatchContext
    ) -> Subject:
        """
        Returns the subject whose permissions and identity this dispatch runs under.

        With an integration, that integration's `authorized_subject` acts, as in the
        builder, automation and dashboard. Without one, the dispatch context's
        actor acts instead. Either way, its changes are reported as made by the
        dispatch context's `action_source` when it has one. This is the only place
        a Local Baserow service type may resolve its subject.

        :param service: The service being dispatched.
        :param dispatch_context: The context this dispatch runs in.
        :raises ServiceImproperlyConfiguredDispatchException: When neither an
            integration nor an actor supplies a subject.
        :return: The acting subject.
        """

        if service.integration_id:
            integration = service.integration.specific
            authorized_subject = integration.authorized_subject_including_trash
            if is_identity(authorized_subject) and authorized_subject.profile.trashed:
                raise ServiceImproperlyConfiguredDispatchException(
                    "The integration's authorized identity is trashed"
                )

            # Nullable, and an import can leave the authorized user null. Refuse
            # rather than let a `None` reach a permission check as anonymous.
            if authorized_subject is None:
                raise ServiceImproperlyConfiguredDispatchException(
                    "The integration has no authorized subject"
                )
            acting_user = authorized_subject
        elif dispatch_context.actor is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "No integration selected"
            )
        else:
            acting_user = dispatch_context.actor

        if dispatch_context.action_source is not None:
            set_action_source(acting_user, dispatch_context.action_source)
        return acting_user

    def requires_integration(self, service: ServiceSubClass) -> bool:
        """
        A Local Baserow service needs an integration only to supply a user, and a
        dispatch source can supply one itself. `get_acting_user` refuses the
        dispatch when neither is there.

        :param service: The service in question.
        :return: Whether an integration is required.
        """

        return False

    def before_dispatch(
        self,
        service: ServiceSubClass,
        dispatch_context: DispatchContext,
    ) -> None:
        """Record when this service uses an authorized identity."""

        if not service.integration_id:
            return

        integration = service.integration.specific
        if not integration.authorized_subject_type:
            return

        subject_type = subject_type_registry.get(integration.authorized_subject_type)
        subject = integration.authorized_subject
        if subject is not None:
            subject_type.track_usage(subject)

    def get_schema_for_return_type(
        self, service: ServiceSubClass, properties: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Responsible for returning the JSON Schema object based on whether the
        service returns a list.

        :param service: The service we are generating a schema for.
        :param properties: A dictionary of properties which describe this service.
        :return: A JSON Schema formatted dictionary.
        """

        if self.returns_list(service):
            return {
                "items": {"type": "object", "properties": properties},
                "title": self.get_schema_name(service),
                "type": "array",
            }
        else:
            return {
                "properties": properties,
                "title": self.get_schema_name(service),
                "type": "object",
            }


class LocalBaserowSubjectReadableTablesMixin:
    """
    Lists and checks the tables a subject may read through a service type, for
    consumers that act as a subject of their own rather than through an
    integration, like an Agent with its run identity.
    """

    read_operations = (ListRowsDatabaseTableOperationType.type,)
    # Whether the form choices hold the views of each table, for a form with a
    # view picker.
    form_choices_with_views = False

    def can_subject_read(
        self,
        service: LocalBaserowTableService,
        subject: Optional[Subject],
        workspace: Workspace,
    ) -> bool:
        """
        A subject needs the type's read permissions on the whole table, in the
        consumer's workspace. Without a selected table there is nothing to read.

        :param service: The specific service.
        :param subject: The subject the consumer acts as, or None for none.
        :param workspace: The workspace the consumer acts in.
        :return: Whether the subject may read what the service reads.
        """

        if service.table_id is None:
            return True
        return service.table_id in self.get_subject_readable_table_ids(
            [service], subject, workspace
        )

    def get_subject_readable_table_ids(
        self,
        services: List[LocalBaserowTableService],
        subject: Optional[Subject],
        workspace: Workspace,
        operations: Optional[Tuple[str, ...]] = None,
    ) -> Set[int]:
        """
        Like `can_subject_read`, for many services in one permission check.

        :param services: The specific services, with their tables.
        :param subject: The subject the consumer acts as, or None for none.
        :param workspace: The workspace the consumer acts in.
        :param operations: The operations the subject needs on a table instead of
            the type's read operations, for a consumer that does more than read.
        :return: The ids of the services' tables the subject may read.
        """

        if subject is None:
            return set()
        tables = {
            service.table_id: service.table
            for service in services
            if service.table_id is not None
        }
        checks_by_table_id = {
            table_id: [
                PermissionCheck(subject, operation, table)
                for operation in operations or self.read_operations
            ]
            for table_id, table in tables.items()
            if table.database.workspace_id == workspace.id
            and not TrashHandler.item_has_a_trashed_parent(table, check_item_also=True)
        }
        if not checks_by_table_id:
            return set()
        allowed = CoreHandler().check_multiple_permissions(
            [check for checks in checks_by_table_id.values() for check in checks],
            workspace=workspace,
        )
        return {
            table_id
            for table_id, checks in checks_by_table_id.items()
            if all(allowed[check] is True for check in checks)
        }

    def get_form_choices(
        self, subject: Optional[Subject], workspace: Workspace
    ) -> Dict[str, List[Dict]]:
        """
        The databases and tables readable by the subject, shared by types
        requiring the same permissions.

        :param subject: The subject the consumer acts as, or None for none.
        :param workspace: The workspace the consumer acts in.
        :return: ``databases`` for the table selector, empty without a subject.
        """

        if subject is None:
            return {"databases": []}
        subject_type = subject_type_registry.get_by_model(subject).type
        return local_cache.get(
            f"local_baserow_form_choices_{subject_type}_{subject.pk}_"
            f"{workspace.id}_{self.read_operations}_{self.form_choices_with_views}",
            lambda: {"databases": self._list_readable_databases(subject, workspace)},
        )

    def _list_readable_databases(
        self, subject: Subject, workspace: Workspace
    ) -> List[Dict]:
        """
        :param subject: The subject the tables are listed for.
        :param workspace: The workspace the tables are in.
        :return: The serialized databases holding a table whose rows the subject
            may list, with only those tables, and their views when the form
            picks one.
        """

        databases = LocalBaserowIntegrationType.get_local_baserow_databases_for(
            subject, workspace, with_views=self.form_choices_with_views
        )
        checks = [
            PermissionCheck(subject, operation, table)
            for database in databases
            for table in database.tables
            for operation in self.read_operations
        ]
        allowed = CoreHandler().check_multiple_permissions(checks, workspace=workspace)
        unreadable_ids = {
            check.context.id for check in checks if allowed[check] is not True
        }
        serialized = LocalBaserowDatabaseSerializer(databases, many=True).data
        return [
            {
                **database,
                "tables": tables,
                "views": [
                    view
                    for view in database["views"]
                    if view["table_id"] not in unreadable_ids
                ],
            }
            for database in serialized
            if (
                tables := [
                    table
                    for table in database["tables"]
                    if table["id"] not in unreadable_ids
                ]
            )
        ]


class LocalBaserowTableServiceType(LocalBaserowServiceType):
    """
    The `ServiceType` for `LocalBaserowTableService` subclasses.
    """

    allowed_fields = ["table", "integration"]
    serializer_field_names = ["table_id", "integration_id"]
    # table_id is needed to check configuration
    public_serializer_field_names = ["table_id"]
    serializer_field_overrides = {
        "table_id": serializers.IntegerField(
            required=False,
            allow_null=True,
            help_text="The ID of the database table to read, change or watch.",
        ),
        "integration_id": serializers.IntegerField(
            required=False,
            allow_null=True,
            help_text="The id of the Baserow integration we want the data for.",
        ),
    }

    # Three lists which represent the Baserow `FieldType` which are not permitted
    # as sortable, searchable and filterable in our integrations. These field types
    # may well be sortable, searchable and filterable normally, but not in integrations.
    unsupported_adhoc_sortable_field_types = []
    unsupported_adhoc_searchable_field_types = []
    unsupported_adhoc_filterable_field_types = [
        LinkRowFieldType.type,
        CreatedByFieldType.type,
        LastModifiedByFieldType.type,
        MultipleCollaboratorsFieldType.type,
    ]

    def get_table_ids(self, service: ServiceSubClass) -> Set[int]:
        return {service.table_id} if service.table_id is not None else set()

    def outdates_sample_data(self, changes: Dict[str, Tuple]) -> bool:
        """
        The sample data holds rows of the table the service was tested with,
        keyed by field name. It says nothing about another table.
        """

        return "table" in changes or super().outdates_sample_data(changes)

    class SerializedDict(ServiceDict):
        table_id: int

    def get_acting_user(
        self, service: ServiceSubClass, dispatch_context: DispatchContext
    ) -> Subject:
        """
        Returns the subject whose permissions and identity this dispatch runs under,
        once the service's table is checked to belong to its integration's
        workspace, as the table is read through the integration.

        :param service: The service being dispatched.
        :param dispatch_context: The context this dispatch runs in.
        :raises ServiceImproperlyConfiguredDispatchException: When the table belongs
            to another workspace, or no subject can act.
        :return: The acting subject.
        """

        if service.table_id and not self.is_table_in_integration_workspace(service):
            raise ServiceImproperlyConfiguredDispatchException(
                "The selected table belongs to another workspace."
            )

        return super().get_acting_user(service, dispatch_context)

    def is_table_in_integration_workspace(
        self, service: ServiceSubClass, table: Optional["Table"] = None
    ) -> bool:
        """
        Returns whether the service's table belongs to its integration's workspace,
        as the table is read through the integration. A service without an
        integration has nothing to compare against.

        :param service: The service in question.
        :param table: The service's table, if already at hand.
        :return: True when the table may be read through the integration.
        """

        if not service.integration_id:
            return True

        table = table or service.table
        return IntegrationHandler().is_integration_usable(
            service.integration, workspace_id=table.database.workspace_id
        )

    def get_permission_workspace(self, service: ServiceSubClass) -> Workspace:
        """
        Returns the workspace that permission checks for this service run against.

        With an integration this is the integration's application workspace.
        Without one there is no application, so the target table's workspace is
        used instead.

        :param service: The service being dispatched.
        :return: The workspace to check permissions in.
        """

        if service.integration_id:
            return service.integration.specific.application.workspace

        return service.table.database.workspace

    def _convert_allowed_field_names(self, service, allowed_fields):
        """
        Convert the `field_x` to human fields.
        """

        mapping = {
            field_obj["field"].db_column: field_obj["field"].name
            for field_obj in self.get_table_field_objects(service) or []
        }
        return [mapping.get(f, f) for f in allowed_fields]

    def sanitize_result(self, service, result, allowed_field_names):
        """
        Remove the non public fields from the result.
        """

        allowed_field_names = self._convert_allowed_field_names(
            service, allowed_field_names
        )

        return super().sanitize_result(service, result, allowed_field_names)

    def prepare_value_path(self, service: Service, path: List[str]):
        if len(path) < 1:
            return path

        db_column, *rest = path

        human_name = db_column

        for field_obj in self.get_table_field_objects(service) or []:
            if field_obj["field"].db_column == db_column:
                human_name = field_obj["field"].name
                break

        return [human_name, *rest]

    def _prepare_one_row(self, mapping, row):
        def convert(key, value):
            if key in mapping:
                return mapping[key]["type"].to_runtime_formula_value(
                    mapping[key]["field"], value
                )
            return value

        return {key: convert(key, value) for key, value in row.items()}

    def _prepare_result(self, table_model, dispatch_result):
        mapping = {
            field_obj["field"].name: field_obj
            for field_obj in table_model.get_field_objects() or []
        }

        if self._returns_list:
            return {
                **dispatch_result,
                "results": [
                    self._prepare_one_row(mapping, r)
                    for r in dispatch_result["results"]
                ],
            }

        else:
            return self._prepare_one_row(mapping, dispatch_result)

    def build_queryset(
        self,
        service: LocalBaserowTableService,
        table: "Table",
        dispatch_context: DispatchContext,
        model: Optional[Type["GeneratedTableModel"]] = None,
    ) -> QuerySet:
        """
        Build the queryset for this table, checking for the appropriate permissions.
        """

        CoreHandler().check_permissions(
            self.get_acting_user(service, dispatch_context),
            ListRowsDatabaseTableOperationType.type,
            workspace=table.database.workspace,
            context=table,
        )

        if not model:
            model = self.get_table_model(service)

        queryset = self.get_table_queryset(service, table, dispatch_context, model)
        return queryset

    def get_table_queryset(
        self,
        service: ServiceSubClass,
        table: "Table",
        dispatch_context: DispatchContext,
        model: Type["GeneratedTableModel"],
    ):
        """Return the queryset for this model."""

        only_field_names = self.get_used_field_names(service, dispatch_context)

        return model.objects.all().enhance_by_fields(
            only_field_ids=extract_field_ids_from_list(only_field_names)
            if only_field_names is not None
            else None
        )

    def enhance_queryset(self, queryset):
        return (
            super()
            .enhance_queryset(queryset)
            .select_related(
                "table__database__workspace",
                "table__data_sync",
            )
        )

    def resolve_service_formulas(
        self,
        service: ServiceSubClass,
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        A hook called before the `LocalBaserowTableServiceType` subclass dispatch
        calls. It ensures we check the service has a `Table` before execution.

        :param service: A `LocalBaserowTableService` instance.
        :param dispatch_context: The dispatch_context instance used to
            resolve formulas (if any).
        :raises ServiceImproperlyConfiguredDispatchException: When we try and dispatch
            a service that has no integration or `Table` associated with it, or if the
            integration/table/database is trashed.
        """

        if service.table_id is None:
            raise ServiceImproperlyConfiguredDispatchException("No table selected")

        if TrashHandler.item_has_a_trashed_parent(service.table, check_item_also=True):
            raise ServiceImproperlyConfiguredDispatchException(
                "The selected table is trashed"
            )

        # When an integration is assigned but has been trashed (excluded by the
        # no-trash manager, so the relation resolves to None), the service can't be
        # dispatched until it is restored. Report it as a configuration error rather
        # than dereferencing a None integration. An *unset* integration is left to
        # `get_acting_user`, which falls back to the dispatch context's actor (e.g. a
        # database workflow action supplies the clicking user) and only refuses the
        # dispatch when neither an integration nor an actor is available.
        if (
            service.integration_id is not None
            and not Integration.objects.filter(id=service.integration_id).exists()
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "The integration used by this service has been trashed."
            )

        return super().resolve_service_formulas(service, dispatch_context)

    def import_property_name(
        self, property_name: Union[str, int], id_mapping: Dict[str, Any]
    ) -> Optional[str]:
        """
        Responsible for taking a Local Baserow property name (`Field.db_column`),
        using the ID mapping, amd extracting its mapped ID in a new workspace. If the
        field ID isn't present in the mapping, then the field was never serialized as
        it was deleted.

        :param property_name: The property name we want to import.
        :param id_mapping: The ID mapping dictionary.
        :return: The new property name, or None if the field was deleted.
        """

        if (
            property_name
            and "database_fields" in id_mapping
            and property_name.startswith("field_")
        ):
            field_id = get_field_id_from_field_key(property_name)
            new_field_id = id_mapping["database_fields"].get(field_id)
            return f"field_{new_field_id}" if new_field_id else None
        return property_name

    def extract_properties(
        self, service: Service, path: List[str], **kwargs
    ) -> List[str]:
        """
        Given a list of formula path parts, call the ServiceType's
        extract_properties() method and return a set of unique field IDs.

        E.g. given that path is: ['field_5191', 'something'], returns the
        following: ['field_5191']

        Returns None if the Field ID is not found.

        The path can contain one or more parts, depending on the field type
        and the formula. Some examples of `path` are:

        An element that specifies a specific field:
            ['field_5439']

        An element that uses a Link Row Field formula:
            ['field_5569', '0', 'value']
        """

        # If the path length is greater or equal to 1, then we have
        # the current data source formula format of row and field.

        if len(path) >= 1:
            field_dbname, *rest = path
        else:
            # When path is empty, e.g. `get('data_source.606')`, we should
            # return all fields since we don't know which specific fields
            # are needed.
            if field_objects := self.get_table_field_objects(service):
                return ["id"] + [
                    field_object["field"].db_column for field_object in field_objects
                ]

            # In any other scenario, we have a formula that is not a format we
            # can currently parse properly, so we return an empty list.
            return []

        # If the field_dbname doesn't start with "field_" and isn't "id" it probably
        # means that the formula is invalid.
        if not str(field_dbname).startswith("field_") and field_dbname != "id":
            return []

        return [field_dbname]

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Updates the field ids in the path.

        For context path data there is no row ID, as it represents the structure of the
        overall data, and not a specific row.
        """

        # Only process the path name if it includes at least one database field id
        if len(path) >= 1:
            field_dbname, *rest = path
        else:
            return path

        if field_dbname == "id":
            return path

        # Apply the mapping in case it is present for this field. Like in
        # `import_path`, an unmapped field keeps its reference.
        imported_field_dbname = (
            self.import_property_name(field_dbname, id_mapping) or field_dbname
        )

        return [imported_field_dbname, *rest]

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        Get the table and field IDs from the mapping if they exist.
        """

        if prop_name == "table_id" and "database_tables" in id_mapping:
            # A duplicate stays in the same workspace, so a table outside the
            # duplicated scope is still the right target. An import, a template
            # install included, can land in another workspace, where a kept id
            # would reach a table the importer cannot see.
            config = kwargs.get("import_export_config")
            keeps = getattr(config, "keeps_unmapped_references", False)
            unmapped = value if keeps else None
            return id_mapping["database_tables"].get(value, unmapped)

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
        instance: Optional[ServiceSubClass] = None,
    ) -> Dict[str, Any]:
        """Load the table instance instead of the ID."""

        # Check if we already have a table. We may have already
        # added it in `LocalBaserowViewServiceType.prepare_values`.
        if "table_id" in values and "table" not in values:
            table_id = values.pop("table_id")
            if table_id is not None:
                try:
                    table = TableService().get_table(user, table_id)
                except TableDoesNotExist:
                    raise DRFValidationError(
                        f"The table with ID {table_id} does not exist."
                    )
                values["table"] = table
            else:
                values["table"] = None

        values = super().prepare_values(values, user, instance)
        self._check_table_workspace(values, instance)
        return values

    def _check_table_workspace(
        self, values: Dict[str, Any], instance: Optional[ServiceSubClass] = None
    ):
        """
        Validates that the service's table belongs to its integration's workspace,
        as the table is read through the integration.

        :param values: The prepared values.
        :param instance: The current instance if it exists.
        :raises RequestBodyValidationException: When the table belongs to another
            workspace.
        """

        table = (
            values["table"] if "table" in values else getattr(instance, "table", None)
        )
        integration = (
            values["integration"]
            if "integration" in values
            else getattr(instance, "integration", None)
        )
        if table is None or integration is None:
            return

        if not IntegrationHandler().is_integration_usable(
            integration, workspace_id=table.database.workspace_id
        ):
            raise RequestBodyValidationException(
                {
                    "table_id": [
                        {
                            "detail": f"The table with ID {table.id} is not related "
                            "to the given workspace.",
                            "code": "invalid_table",
                        }
                    ]
                }
            )

    def export_prepared_values(self, instance: Service) -> dict[str, any]:
        values = super().export_prepared_values(instance)
        if "integration" in values:
            # Use the FK column rather than the resolved object: the integration
            # may be trashed (so the relation resolves to None) but its id must
            # still be captured, otherwise undoing a change away from a trashed
            # integration would clear the relation instead of restoring it.
            del values["integration"]
            values["integration_id"] = instance.integration_id
        if "table" in values:
            # Use the FK column rather than the resolved object so a trashed table
            # (relation resolves to None) still captures its id, and so the
            # exported key is consistently `table_id` whether or not a table is set.
            del values["table"]
            values["table_id"] = instance.table_id
        return values

    def generate_schema(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Responsible for generating a dictionary in the JSON Schema spec. This helps
        inform the frontend data source form and data explorer about the type of
        schema the service is interacting with.

        :param service: A `LocalBaserowTableService` subclass.
        :param allowed_fields: The properties which are allowed to be included in the
            generated schema.
        :return: A schema dictionary, or None if no `Table` has been applied.
        """

        if service.table_id is None:
            return None

        properties = self.get_table_properties(service)

        # When a schema is being generated, we will exclude properties that the
        # Application creator did not actively configure. A configured property
        # is one that the Application is using in a formula, configuration
        # setting, or schema property.
        if allowed_fields is not None:
            allowed_fields = set(allowed_fields)
            properties = {
                field: value
                for field, value in properties.items()
                if field in allowed_fields
            }

        return self.get_schema_for_return_type(service, properties)

    def get_table_properties(
        self, service: ServiceSubClass
    ) -> Optional[Dict[str, Any]]:
        """
        Returns the properties of the service's table, cached globally per table.

        Building the properties serializes every field of the table, which costs a
        query per field, so anything that needs them more than once per request
        must go through this method rather than `_get_table_properties`. The cache
        entry is invalidated through `table_{table_id}__service_invalidate_key`
        whenever the table or its fields change.

        :param service: A `LocalBaserowTableService` subclass.
        :return: A schema dictionary, or None if no `Table` has been applied.
        """

        if service.table_id is None:
            return None

        return global_cache.get(
            f"table_{service.table_id}__service_schema",
            default=lambda: self._get_table_properties(service),
            invalidate_key=f"table_{service.table_id}__service_invalidate_key",
            timeout=SCHEMA_CACHE_TTL,
        )

    def _get_table_properties(
        self, service: ServiceSubClass
    ) -> Optional[Dict[str, Any]]:
        """
        Extracts the properties from the table model fields.

        :param service: A `LocalBaserowTableService` subclass.
        :return: A schema dictionary, or None if no `Table` has been applied.
        """

        field_objects = self.get_table_field_objects(service)

        if field_objects is None:
            return None

        properties = {
            "id": {
                "type": "number",
                "title": "Id",
                "sortable": False,
                "filterable": False,
                "searchable": False,
            }
        }
        for field_object in field_objects:
            field_type = field_object["type"]
            # Only `TextField` has a default value at the moment.
            field = field_object["field"]
            default_value = getattr(field, "text_default", None)
            # `data_schema` leaves out what a field type says isn't about the
            # data, such as a button's action state.
            field_serializer = field_type.get_serializer(
                field, FieldSerializer, extra_params={"data_schema": True}
            )
            properties[field.db_column] = {
                "title": field.name,
                "default": default_value,
                "searchable": field_type.is_searchable(field)
                and field_type.type
                not in self.unsupported_adhoc_searchable_field_types,
                "sortable": field_type.check_can_order_by(field, DEFAULT_SORT_TYPE_KEY)
                and field_type.type not in self.unsupported_adhoc_sortable_field_types,
                "filterable": field_type.check_can_filter_by(field)
                and field_type.type
                not in self.unsupported_adhoc_filterable_field_types,
                "original_type": field_type.type,
                "metadata": field_serializer.data,
            } | self.get_json_type_from_response_serializer_field(field, field_type)

        return properties

    def get_schema_name(self, service: ServiceSubClass) -> str:
        """
        The default `LocalBaserowTableService` schema name.

        :param service: The service we want to generate a schema `title` with.
        :return: A string.
        """

        return f"Table{service.table_id}Schema"

    def get_used_field_names(
        self, service: LocalBaserowTableService, dispatch_context: DispatchContext
    ) -> Optional[List[str]]:
        """
        Retrieves the list of used field for this dispatch_context.

        :param service: The service used for the dispatch.
        :param dispatch_context: The context object.

        Returns: A list of field names associated with the service ID if available,
          otherwise None.
        """

        if isinstance(dispatch_context.public_allowed_properties, dict):
            return dispatch_context.public_allowed_properties.get("all", {}).get(
                service.id, []
            )

        return None

    def get_table_model(
        self, service: LocalBaserowTableService
    ) -> Optional["GeneratedTableModel"]:
        """
        Returns the model for the table associated with the given service.
        """

        if not service.table_id:
            return None

        return service.table.get_model()

    def get_table_field_objects(
        self, service: LocalBaserowTableService
    ) -> List[Dict] | None:
        """
        Returns the fields objects of the table of the given service.

        :param service: The service we want the fields for.
        :returns: The field objects from the table model.
        """

        model = self.get_table_model(service)

        if model is None:
            return None

        return model.get_field_objects()

    def get_context_data(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        return self._get_table_context_data(service, allowed_fields)

    def get_public_context_data(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        return self._get_table_context_data(service, allowed_fields)

    def get_context_option_names(self, service: ServiceSubClass) -> set[str]:
        """The table context data only holds select options of the table fields."""

        return set(self._get_table_context_data(service) or {})

    def _get_table_context_data(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Expose table options independently of how the service dispatches rows."""
        if service.table_id is None:
            return None

        context_data = global_cache.get(
            f"table_{service.table_id}__service_context_data",
            default=lambda: self._get_context_data(service),
            invalidate_key=f"table_{service.table_id}__service_invalidate_key",
            timeout=SCHEMA_CACHE_TTL,
        )

        # When a context_data is being generated, we will exclude properties that
        # the Application creator did not actively configure. A configured property
        # is one that the Application is using in a formula, configuration
        # setting, or schema property.
        if allowed_fields is not None:
            allowed_fields = set(allowed_fields)
            context_data = {
                field: value
                for field, value in context_data.items()
                if field in allowed_fields
            }

        return context_data

    def _get_context_data(self, service: ServiceSubClass) -> Dict[str, Any]:
        field_objects = self.get_table_field_objects(service)

        if field_objects is None:
            return None

        ret = {}
        for field_object in field_objects:
            field_type = field_object["type"]
            if field_type.can_have_select_options:
                # Like the data schema, without the properties of field extensions,
                # which would otherwise be looked up for every field.
                field_serializer = field_type.get_serializer(
                    field_object["field"],
                    FieldSerializer,
                    extra_params={"data_schema": True},
                )
                ret[field_object["name"]] = field_serializer.data["select_options"]

        return ret

    def get_context_data_schema(
        self, service: ServiceSubClass, allowed_fields: Optional[List[str]] = None
    ) -> Optional[Dict[str, Any]]:
        if service.table_id is None:
            return None

        properties = global_cache.get(
            f"table_{service.table_id}__service_context_data_schema",
            default=lambda: self._get_context_data_properties(service),
            invalidate_key=f"table_{service.table_id}__service_invalidate_key",
            timeout=SCHEMA_CACHE_TTL,
        )

        if allowed_fields is not None:
            allowed_fields = set(allowed_fields)
            properties = {
                field: value
                for field, value in properties.items()
                if field in allowed_fields
            }

        if len(properties) == 0:
            return None

        return {
            "type": "object",
            "title": service.table.name,
            "properties": properties,
        }

    def _get_context_data_properties(
        self, service: ServiceSubClass
    ) -> Optional[Dict[str, Any]]:
        """
        Returns the context data properties for the table associated with the service.
        """

        field_objects = self.get_table_field_objects(service)

        if field_objects is None:
            return None

        properties = {}
        for field_object in field_objects:
            if field_object["type"].can_have_select_options:
                properties[field_object["name"]] = {
                    "type": "array",
                    "title": field_object["field"].name,
                    "default": None,
                    "items": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "string"},
                            "id": {"type": "number"},
                            "color": {"type": "string"},
                        },
                    },
                }

        return properties

    def get_json_type_from_response_serializer_field(
        self, field, field_type
    ) -> Dict[str, Any]:
        """
        Responsible for taking a `Field` and `FieldType`, getting the field type's
        response serializer field, and passing it into our serializer to JSON type
        mapping method, `guess_json_type_from_response_serializer_field`.

        :param field: The Baserow Field we want a type for.
        :param field_type: The Baserow FieldType we want a type for.
        :return: A dictionary to add to our schema.
        """

        serializer_field = field_type.get_response_serializer_field(field)
        return guess_json_type_from_response_serializer_field(serializer_field)


class LocalBaserowViewServiceType(LocalBaserowTableServiceType):
    """
    The `ServiceType` for `LocalBaserowViewService` subclasses.
    """

    def is_filtered(self, service, dispatch_context):
        """Include filters configured on the selected database view."""
        return bool(
            service.view_id and service.view.viewfilter_set.exists()
        ) or super().is_filtered(service, dispatch_context)

    @property
    def allowed_fields(self):
        return super().allowed_fields + ["view"]

    @property
    def serializer_field_names(self):
        return super().serializer_field_names + ["view_id"]

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            "view_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The ID of a view of the table, to use only the rows it "
                "shows, or null for all of them.",
            ),
        }

    class SerializedDict(LocalBaserowTableServiceType.SerializedDict):
        view_id: int

    def enhance_queryset(self, queryset):
        return (
            super()
            .enhance_queryset(queryset)
            .prefetch_related(
                "view__viewfilter_set",
                "view__filter_groups",
                "view__viewsort_set",
                "view__viewgroupby_set",
            )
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
    ):
        """
        Get the view ID from the mapping if it exists.
        """

        if prop_name == "view_id" and "database_views" in id_mapping:
            return id_mapping["database_views"].get(value, None)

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
        instance: Optional[ServiceSubClass] = None,
    ) -> Dict[str, Any]:
        """Load the table & view instance instead of the ID."""

        # Call the super first as it'll fetch the table for us.
        values = super().prepare_values(values, user, instance)

        if "table" in values:
            # Reset the view if the table has changed or has been cleared.
            if (
                "view_id" not in values
                and instance
                and instance.view_id
                and (
                    values["table"] is None
                    or instance.view.table_id != values["table"].id
                )
            ):
                values["view"] = None

        if "view_id" in values:
            view_id = values.pop("view_id")
            if view_id is not None:
                try:
                    view = ViewService().get_view(user, view_id)
                except ViewDoesNotExist as exc:
                    raise DRFValidationError(
                        detail={
                            "detail": f"The view with ID {view_id} does not exist.",
                            "error": "view_does_not_exist",
                        },
                        code="view_does_not_exist",
                    ) from exc

                # A view the service already uses is kept as is, and so is one
                # that an undo or redo restores, so only a view which is being
                # newly set is checked.
                view_is_being_set = (
                    getattr(instance, "view_id", None) != view.id
                    and not is_replaying_action()
                )
                if (
                    view_is_being_set
                    and not view_ownership_type_registry.get(
                        view.ownership_type
                    ).can_be_used_by_integrations
                ):
                    raise DRFValidationError(
                        detail={
                            "detail": f"The view with ID {view_id} can't be used "
                            "because of its ownership type.",
                            "error": "invalid_view",
                        },
                        code="invalid_view",
                    )

                # If we're PATCHing with a `table_id` alongside the `view_id`,
                # validate with that table, otherwise we're PATCHing with just a
                # `view_id`, so we need to validate against the instance's table.
                table_to_validate = values.get(
                    "table", getattr(instance, "table", None)
                )

                # This isn't possible in the UI, but if a REST API request
                # sends us a `view_id` without a `table_id` existing on the
                # instance or in the values, we'll raise a 400.
                if not table_to_validate:
                    raise DRFValidationError(
                        detail={
                            "detail": "A table ID is required alongside the view ID.",
                            "error": "required",
                        },
                        code="required",
                    )

                # Check that the view table_id match the given table
                if view.table_id != table_to_validate.id:
                    raise DRFValidationError(
                        detail={
                            "detail": f"The view with ID {view_id} is not related "
                            f"to the given table {table_to_validate.id}.",
                            "error": "invalid_view",
                        },
                        code="invalid_view",
                    )
                else:
                    # Add the missing table
                    values["table"] = view.table
                values["view"] = view
            else:
                values["view"] = None

        return super().prepare_values(values, user, instance)

    def export_prepared_values(self, instance: Service) -> dict[str, any]:
        values = super().export_prepared_values(instance)
        if "view" in values:
            del values["view"]
            values["view_id"] = instance.view_id
        return values


class LocalBaserowTableRowsListServiceTypeMixin(ListServiceTypeMixin):
    """
    For services returning a list of rows of their table, allowing them to be used
    as collection data source.
    """

    def get_name_property(self, service: ServiceSubClass) -> Optional[str]:
        """
        Returns the primary field name.
        """

        if service.table_id:
            primary_field = service.table.field_set.filter(primary=True).first()
            return getattr(primary_field, "db_column", None)
        else:
            return None

    def import_path(self, path, id_mapping):
        """
        Updates the field ids in the path.
        """

        # If the path length is greater or equal to two, then we have
        # the current data source formula format of row, and field.
        if len(path) >= 2:
            row, field_dbname, *rest = path
        else:
            # In any other scenario, we have a formula that is not a format we
            # can currently import properly, so we return the path as is.
            return path

        # If the field_dbname starts with anything other than "field_", it
        # implies that the path is not a valid one for this service type or the name
        # is the id.
        #
        # E.g. if the Page Designer changes a Data Source service type from
        # List Rows to Get Row, any Element using the Data Source will have
        # an invalid formula. E.g. instead of ["field_5165"], the path would
        # be [0, "field_5165"].
        #
        # When this is the case, do not attempt to import the formula.
        if not str(field_dbname).startswith("field_"):
            return path

        # Apply the mapping in case it is present for this field
        imported_field_dbname = (
            self.import_property_name(field_dbname, id_mapping) or field_dbname
        )

        return [row, imported_field_dbname, *rest]

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Updates the field ids in the path.

        The builder's data source context reads the table structure, so its paths
        start with the field, e.g. `["field_1", "select_options"]`. The automation
        previous node and current node providers read the dispatched rows, so their
        paths start with a row index or `*`, e.g. `["*", "field_1"]`.
        """

        if len(path) >= 2 and not self._is_field_path_part(path[0]):
            return self.import_path(path, id_mapping)

        return super().import_context_path(path, id_mapping, **kwargs)

    @staticmethod
    def _is_field_path_part(part: Any) -> bool:
        return part == "id" or str(part).startswith("field_")

    def get_record_names(
        self,
        service: LocalBaserowListRows,
        record_ids: List[int],
        dispatch_context: DispatchContext,
    ) -> Dict[str, str]:
        """
        Return the record name associated with each one of the provided record ids.

        :param service: The table service.
        :param record_ids: A list containing the record identifiers.
        :param dispatch_context: The context used for the dispatch.
        :return: A dictionary mapping each record id to its name.
        :raises ServiceImproperlyConfiguredDispatchException: When service has no
            associated table.
        :raises ServiceImproperlyConfiguredDispatchException: When the table is trashed.
        """

        if not service.table_id:
            raise ServiceImproperlyConfiguredDispatchException("No table selected")
        try:
            table = TableHandler().get_table(service.table_id)
            # NOTE: This is an expensive operation, so in the future we need to
            # calculate the list of used fields for searching/sorting/filtering
            # and pass them to `get_model`.
            # See: https://gitlab.com/baserow/baserow/-/issues/3062
            model = table.get_model()
            queryset = self.build_queryset(
                service, table, dispatch_context, model
            ).filter(pk__in=record_ids)
            record_names = {row.id: str(row) for row in queryset}
            return record_names
        except TableDoesNotExist as e:
            raise ServiceImproperlyConfiguredDispatchException(
                "The selected table is trashed"
            ) from e


class LocalBaserowListRowsUserServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    LocalBaserowTableRowsListServiceTypeMixin,
    LocalBaserowTableServiceSearchableMixin,
    LocalBaserowTableServiceFilterableMixin,
    LocalBaserowTableServiceSortableMixin,
    LocalBaserowViewServiceType,
):
    """
    This service gives access to a list of rows from the same Baserow instance as the
    one hosting the application.
    """

    type = "local_baserow_list_rows"
    form_choices_with_views = True
    model_class = LocalBaserowListRows
    dispatch_types = [
        DispatchTypes.DATA,
        DispatchTypes.ACTION,
    ]
    serializer_mixins = (
        LocalBaserowTableServiceFilterableMixin.mixin_serializer_mixins
        + LocalBaserowTableServiceSortableMixin.mixin_serializer_mixins
    )

    @property
    def simple_formula_fields(self):
        return (
            super().simple_formula_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_simple_formula_fields
        )

    @property
    def allowed_fields(self):
        return (
            super().allowed_fields
            + LocalBaserowTableServiceFilterableMixin.mixin_allowed_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_allowed_fields
            + ["default_result_count"]
        )

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + LocalBaserowTableServiceSortableMixin.mixin_serializer_field_names
            + LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_names
            + LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_names
            + ["default_result_count"]
        )

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            **LocalBaserowTableServiceSortableMixin.mixin_serializer_field_overrides,
            **LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_overrides,
            **LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_overrides,
        }

    @property
    def serializer_field_extra_kwargs(self) -> dict[str, dict[str, Any]]:
        return {
            "default_result_count": {
                "help_text": "How many rows to return at once, 20 when not set and at "
                f"most {settings.INTEGRATION_LOCAL_BASEROW_PAGE_SIZE_LIMIT}."
            }
        }

    class SerializedDict(
        LocalBaserowViewServiceType.SerializedDict,
        LocalBaserowTableServiceSortableMixin.SerializedDict,
        LocalBaserowTableServiceSearchableMixin.SerializedDict,
        LocalBaserowTableServiceFilterableMixin.SerializedDict,
    ):
        default_result_count: int

    def get_max_result_limit(self, service: Service):
        return settings.INTEGRATION_LOCAL_BASEROW_PAGE_SIZE_LIMIT

    def get_default_result_limit(self, service: Service):
        return service.default_result_count

    def dispatch_data(
        self,
        service: LocalBaserowListRows,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Returns a list of rows from the table stored in the service instance.

        :param service: the local baserow get row service.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: The context used for the dispatch.
        :return: The list of rows.
        """

        offset, count = dispatch_context.range(service)

        if count is None:
            count = self.get_default_result_limit(service)

        if count == 0:
            # Shortcut to prevent further computations for this DS as we don't want to
            # return results
            return None

        only_field_names = self.get_used_field_names(service, dispatch_context)

        table = service.table
        table_model = self.get_table_model(service)

        queryset = self.build_queryset(
            service, table, dispatch_context, model=table_model
        )

        if only_field_names is not None:
            # Maybe some fields were deleted in the meantime
            # Let's check we still have them
            available_fields = set(
                [fo["name"] for fo in (self.get_table_field_objects(service) or [])]
                + ["id"]
            )

            # Ensure that only used fields are fetched from the database.
            queryset = queryset.only(
                # We keep the order field here as the serializer needs it
                *available_fields.intersection(only_field_names),
                "order",
            )

        # Narrowing to one record targets the data source being dispatched. A
        # data source dispatched to resolve that one's formulas (e.g. a filter
        # looking up another data source) must not be narrowed too, as the
        # record id belongs to a different table.
        if (
            dispatch_context.only_record_id is not None
            and dispatch_context.is_adhoc_refinable(service)
        ):
            queryset = queryset.filter(id=dispatch_context.only_record_id)

        # We query one more row to be able to know if there is another page that can be
        # loaded.
        fake_count = min(self.get_max_result_limit(service), count) + 1

        rows = list(queryset[offset : offset + fake_count])

        has_next_page = len(rows) == fake_count

        return {
            "results": rows[:-1] if has_next_page else rows,
            "has_next_page": has_next_page,
            "baserow_table_model": table_model,
            "public_allowed_properties": only_field_names,
        }

    def dispatch_transform(self, dispatch_data: Dict[str, Any]) -> DispatchResult:
        """
        Given the rows found in `dispatch_data`, serializes them.

        :param dispatch_data: The data generated by `dispatch_data`.
        :return: The list of rows.
        """

        if dispatch_data is None:
            return DispatchResult(
                data={
                    "results": [],
                    "has_next_page": False,
                }
            )

        field_ids = (
            extract_field_ids_from_list(dispatch_data["public_allowed_properties"])
            if isinstance(dispatch_data["public_allowed_properties"], list)
            else None
        )

        serializer = get_row_serializer_class(
            dispatch_data["baserow_table_model"],
            RowSerializer,
            is_response=True,
            field_ids=field_ids,
            user_field_names=True,
        )

        result = self._prepare_result(
            dispatch_data["baserow_table_model"],
            {
                "results": serializer(dispatch_data["results"], many=True).data,
                "has_next_page": dispatch_data["has_next_page"],
            },
        )

        return DispatchResult(data=result)


class LocalBaserowAggregateRowsUserServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    LocalBaserowTableServiceSearchableMixin,
    LocalBaserowTableServiceFilterableMixin,
    LocalBaserowViewServiceType,
):
    """
    This service gives access to aggregations over fields in a Baserow table or view.
    """

    type = "local_baserow_aggregate_rows"
    form_choices_with_views = True
    model_class = LocalBaserowAggregateRows
    # The aggregations the service can compute.
    aggregation_registry = field_aggregation_registry

    def get_configuration_errors(
        self, service: LocalBaserowAggregateRows
    ) -> dict[str, str]:
        return {
            field: "required"
            for field in ("field_id", "aggregation_type")
            if not getattr(service, field)
        }

    dispatch_types = [
        DispatchTypes.DATA,
        DispatchTypes.ACTION,
    ]
    serializer_mixins = LocalBaserowTableServiceFilterableMixin.mixin_serializer_mixins

    # Local Baserow aggregate rows does not currently support the distribution
    # aggregation type, this will be resolved in a future release.
    unsupported_aggregation_types = [DistributionViewAggregationType.type]

    def get_schema_name(self, service: LocalBaserowAggregateRows) -> str:
        """
        The Local Baserow aggregation schema name added to the `title` in
        a JSON Schema object.

        :param service: The service we want to generate a schema `title` with.
        :return: A string.
        """

        return f"Aggregation{service.id}Schema"

    def generate_schema(
        self,
        service: LocalBaserowAggregateRows,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Responsible for generating a dictionary in the JSON Schema spec. Despite
        this service inheriting from `LocalBaserowTableServiceType`, it does not need
        to generate a schema for the table's fields. We instead want to generate
        a schema based on the service's aggregation type.

        :param service: A `LocalBaserowAggregateRows` instance.
        :param allowed_fields: The properties which are allowed to be included in the
            generated schema.
        :return: A schema dictionary, or None if no `field` or `aggregation_type`
            have been applied.
        """

        if not service.field or not service.aggregation_type:
            return None

        # The `result` must be an allowed field, otherwise we have no schema.
        if allowed_fields is not None and "result" not in allowed_fields:
            return {}

        # Pluck out the aggregation type which this service uses. We'll use its
        # declared result metadata to inform the schema and serialization.
        aggregation_type = field_aggregation_registry.get(service.aggregation_type)

        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": {
                "result": {
                    "title": f"{service.field.name} result",
                    **aggregation_type.get_result_schema(service.field.specific),
                }
            },
        }

    def get_context_data(
        self,
        service: LocalBaserowAggregateRows,
        allowed_fields: Optional[List[str]] = None,
    ) -> dict:
        return {
            **(super().get_context_data(service, allowed_fields) or {}),
            **self._get_field_context_data(service, allowed_fields, public=False),
        }

    def get_public_context_data(
        self,
        service: LocalBaserowAggregateRows,
        allowed_fields: Optional[List[str]] = None,
    ) -> dict:
        # Anonymous visitors only need the field to format the result, never its
        # configuration.
        return {
            **(super().get_public_context_data(service, allowed_fields) or {}),
            **self._get_field_context_data(service, allowed_fields, public=True),
        }

    def _get_field_context_data(
        self,
        service: LocalBaserowAggregateRows,
        allowed_fields: Optional[List[str]],
        public: bool,
    ) -> dict:
        context_data = {}
        if service.field and not (
            allowed_fields is not None and "result" not in allowed_fields
        ):
            if public:
                serialized_field = serialize_public_field(service.field)
            else:
                # Like the data schema, this describes the values of the field, so
                # the properties of field extensions are left out.
                serialized_field = field_type_registry.get_serializer(
                    service.field, FieldSerializer, extra_params={"data_schema": True}
                ).data
            context_data["field"] = serialized_field
        return context_data

    def enhance_queryset(self, queryset):
        return (
            super()
            .enhance_queryset(queryset)
            .prefetch_related(
                # The context data serializes the field in its specific form,
                # which reads its constraints.
                Prefetch(
                    "field",
                    queryset=specific_queryset(
                        Field.objects_and_trash.prefetch_related("field_constraints")
                    ),
                ),
                "field__table__database",
            )
        )

    @property
    def simple_formula_fields(self):
        return (
            super().simple_formula_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_simple_formula_fields
        )

    @property
    def allowed_fields(self):
        return (
            super().allowed_fields
            + LocalBaserowTableServiceFilterableMixin.mixin_allowed_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_allowed_fields
            + ["field", "aggregation_type"]
        )

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_names
            + LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_names
        ) + ["field_id", "aggregation_type"]

    @property
    def public_serializer_field_names(self):
        # Visitors of a publicly shared dashboard need the aggregation type to
        # format the result. The field is part of the context data already, the
        # view, filters and search query stay private.
        return super().public_serializer_field_names + ["aggregation_type"]

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            **LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_overrides,
            **LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_overrides,
            "field_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The ID of the field to summarise, one of the fields of the "
                "table.",
            ),
        }

    @property
    def serializer_field_extra_kwargs(self) -> dict[str, dict[str, Any]]:
        names = ", ".join(
            f"`{name}`" for name in field_aggregation_registry.get_types()
        )
        return {
            "aggregation_type": {
                "help_text": f"How to summarise the field: {names}. Each works with "
                "some types of field only, for example `sum` with numbers, `max_date` "
                "with dates and `checked_count` with booleans. Send it together with "
                "`field_id`."
            }
        }

    class SerializedDict(
        LocalBaserowViewServiceType.SerializedDict,
        LocalBaserowTableServiceSearchableMixin.SerializedDict,
        LocalBaserowTableServiceFilterableMixin.SerializedDict,
    ):
        field_id: int
        aggregation_type: str

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[ServiceSubClass] = None,
    ) -> Dict[str, Any]:
        """
        Check if the aggregation and field combination is valid and
        reset any values that are no longer applicable.

        :param values: The values defining the
            aggregate rows service type.
        :param user: The user on whose behalf the aggregation is
            requested.
        :param instance: The service instance.
        """

        # The table and view will be prepared in the parent
        values = super().prepare_values(values, user, instance)

        # Aggregation types are always checked for compatibility
        # no matter if they have been already set previously
        aggregation_type = values.get(
            "aggregation_type", getattr(instance, "aggregation_type", "")
        )

        if aggregation_type in self.unsupported_aggregation_types:
            raise DRFValidationError(
                detail=f"The {aggregation_type} aggregation type "
                "is not currently supported.",
                code="unsupported_aggregation_type",
            )

        if "table" in values:
            # Reset the field if the table has changed
            if (
                "field_id" not in values
                and instance
                and instance.field_id
                and instance.table != values["table"]
            ):
                values["field"] = None

        if "field_id" in values:
            field = None
            field_id = values.pop("field_id")
            if field_id is not None:
                field = FieldHandler().get_field(field_id)
                # Validate against the `table` in the user-provided `values`,
                # otherwise validate against the persisted `instance.table`.
                table_to_validate = values.get(
                    "table", getattr(instance, "table", None)
                )

                # This isn't possible in the UI, but if a REST API request
                # sends us a `field_id` without a table existing on the
                # instance or in the values, we'll raise a 400.
                if not table_to_validate:
                    raise DRFValidationError(
                        detail={
                            "detail": "A table ID is required alongside the field ID.",
                            "error": "required",
                        },
                        code="required",
                    )

                if field.table_id == table_to_validate.id:
                    values["field"] = field
                else:
                    raise DRFValidationError(
                        detail=f"The field with ID {field_id} is not "
                        "related to the given table.",
                        code="invalid_field",
                    )
            else:
                values["field"] = None

            if aggregation_type and field:
                agg_type = field_aggregation_registry.get(aggregation_type)
                if not agg_type.field_is_compatible(field):
                    raise DRFValidationError(
                        detail=f"The field with ID {field_id} is not compatible "
                        f"with aggregation type {aggregation_type}.",
                        code="invalid_aggregation_raw_type",
                    )
                values["aggregation_type"] = aggregation_type
            else:
                values["aggregation_type"] = ""

        return values

    def export_prepared_values(self, instance: Service) -> dict[str, any]:
        values = super().export_prepared_values(instance)
        if "field" in values:
            del values["field"]
            values["field_id"] = instance.field_id
        return values

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        Responsible for deserializing the `filters` and `field_id` properties.

        :param prop_name: the name of the property being transformed.
        :param value: the value of this property.
        :param id_mapping: the id mapping dict.
        :return: the deserialized version for this property.
        """

        if prop_name == "field_id":
            return import_refinement_field_id(
                value, id_mapping, kwargs.get("import_export_config")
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

    def resolve_service_formulas(
        self,
        service: LocalBaserowAggregateRows,
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        A hook called before the `LocalBaserowTableServiceType` subclass dispatch
        calls. It ensures we check the service has a `Field` and aggregation type
        before execution.

        :param service: A `LocalBaserowAggregateRows` instance.
        :param dispatch_context: The dispatch_context instance used to
            resolve formulas (if any).
        :raises ServiceImproperlyConfiguredDispatchException: When we try and dispatch
            a service that has no `Field` associated with it, or if aggregation type
            is invalid.
        """

        # We need a valid field to dispatch with.
        if not service.field:
            raise ServiceImproperlyConfiguredDispatchException(
                "The field property is missing."
            )

        # We need a valid aggregation type to dispatch with.
        try:
            field_aggregation_registry.get(service.aggregation_type)
        except AggregationTypeDoesNotExist as exc:
            raise ServiceImproperlyConfiguredDispatchException(exc.args[0]) from exc

        return super().resolve_service_formulas(service, dispatch_context)

    def dispatch_data(
        self,
        service: LocalBaserowAggregateRows,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Returns a field aggregation from the table stored in the service instance.

        :param service: the local baserow aggregate rows service.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: The context used for the dispatch.
        :return: Aggregations.
        """

        only_field_names = self.get_used_field_names(service, dispatch_context)
        if only_field_names and "result" not in only_field_names:
            return {"data": {"result": None}}

        try:
            table = service.table
            if service.field.trashed:
                raise ServiceImproperlyConfiguredDispatchException(
                    f"The field with ID {service.field.id} is trashed."
                )
            field = service.field.specific
            model = self.get_table_model(service)
            model_field = model._meta.get_field(field.db_column)
            queryset = self.build_queryset(
                service, table, dispatch_context, model=model
            )
            agg_type = field_aggregation_registry.get(service.aggregation_type)
            result = agg_type.aggregate(queryset, model_field, field)

            return {
                "data": {"result": result},
                "baserow_table_model": model,
                "field": field,
                "service": service,
            }
        except DjangoFieldDoesNotExist as ex:
            raise ServiceImproperlyConfiguredDispatchException(
                f"The field with ID {service.field_id} does not exist."
            ) from ex
        except IncompatibleField as ex:
            raise ServiceImproperlyConfiguredDispatchException(
                f"The field with ID {service.field_id} is not compatible "
                f"with the aggregation type {service.aggregation_type}"
            ) from ex

    def dispatch_transform(
        self,
        data: Dict[str, Any],
    ) -> DispatchResult:
        """
        Responsible for transforming the data returned by the `dispatch_data`
        method into a format that can be used by the frontend.

        :param data: The data generated by `dispatch_data`.
        :return: A dictionary containing the aggregation result.
        """

        # Use the aggregation type's declared result metadata to serialize the
        # aggregation output. This avoids reusing a list-like field serializer for
        # count-like aggregations which return scalars.
        aggregation_type = field_aggregation_registry.get(
            data["service"].aggregation_type
        )
        serializer_field = aggregation_type.get_result_serializer_field(data["field"])
        raw_result = data["data"]["result"]
        result = (
            None
            if raw_result is None
            else serializer_field.to_representation(raw_result)
        )

        return DispatchResult(data={"result": result})

    def extract_properties(
        self, service: Service, path: List[str], **kwargs
    ) -> List[str]:
        """
        Returns the usual properties for this service type.
        """

        if not path:
            # When path is empty, e.g. `get('data_source.123')`, we should
            # return all properties since we don't know which specific
            # properties are needed.
            return ["result"]

        if path[0] == "result":
            return ["result"]

        return super().extract_properties(service, path, **kwargs)


class LocalBaserowGetRowUserServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    LocalBaserowTableServiceSearchableMixin,
    LocalBaserowTableServiceFilterableMixin,
    LocalBaserowTableServiceSortableMixin,
    LocalBaserowTableServiceSpecificRowMixin,
    LocalBaserowViewServiceType,
):
    """
    This service gives access to one specific row from a given table from the same
    Baserow instance as the one hosting the application.
    """

    type = "local_baserow_get_row"
    form_choices_with_views = True
    model_class = LocalBaserowGetRow
    dispatch_types = [
        DispatchTypes.DATA,
        DispatchTypes.ACTION,
    ]
    serializer_mixins = (
        LocalBaserowTableServiceFilterableMixin.mixin_serializer_mixins
        + LocalBaserowTableServiceSortableMixin.mixin_serializer_mixins
    )

    @property
    def simple_formula_fields(self):
        return (
            super().simple_formula_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_simple_formula_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_simple_formula_fields
        )

    @property
    def allowed_fields(self):
        return (
            super().allowed_fields
            + LocalBaserowTableServiceFilterableMixin.mixin_allowed_fields
            + LocalBaserowTableServiceSearchableMixin.mixin_allowed_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_allowed_fields
        )

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_names
            + LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_names
            + LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_names
        )

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            **LocalBaserowTableServiceFilterableMixin.mixin_serializer_field_overrides,
            **LocalBaserowTableServiceSearchableMixin.mixin_serializer_field_overrides,
            **LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_overrides,
            "row_id": FormulaSerializerField(
                help_text="The ID of the row to get. Empty gets the first row that "
                "the view, filters and search leave.",
            ),
        }

    class SerializedDict(
        LocalBaserowViewServiceType.SerializedDict,
        LocalBaserowTableServiceSearchableMixin.SerializedDict,
        LocalBaserowTableServiceFilterableMixin.SerializedDict,
        LocalBaserowTableServiceSpecificRowMixin.SerializedDict,
    ):
        pass

    def import_path(self, path, id_mapping):
        """
        Updates the field ids in the path.
        """

        # If the path length is greater or equal to one, then we have
        # the GetRow data source formula format of `data_source.PK.field`.
        if len(path) >= 1:
            field_dbname, *rest = path
        else:
            # In any other scenario, we have a formula that is not a format we
            # can currently import properly, so we return the path as is.
            return path

        # If the field_dbname starts with anything other than "field_", it
        # implies that the path is not a valid one for this service type.
        #
        # E.g. if the Page Designer changes a Data Source service type from
        # List Rows to Get Row, any Element using the Data Source will have
        # an invalid formula. E.g. instead of ["field_5165"], the path would
        # be [0, "field_5165"].
        #
        # When this is the case, do not attempt to import the formula.
        if not str(field_dbname).startswith("field_"):
            return path

        # Import the mapped field from the ID mapping.
        imported_field_dbname = (
            self.import_property_name(field_dbname, id_mapping) or field_dbname
        )

        return [imported_field_dbname, *rest]

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Update the field ids in the path, similar to `import_path` method.
        """

        return self.import_path(path, id_mapping)

    def dispatch_data(
        self,
        service: LocalBaserowGetRow,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Returns the row targeted by the `row_id` formula from the table stored in the
        service instance.

        :param service: the local baserow get row service.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: The context used for the dispatch.
        :raises ServiceImproperlyConfiguredDispatchException: When no rows are found.
        :return: The rows.
        """

        table = service.table
        only_field_names = self.get_used_field_names(service, dispatch_context)

        table_model = self.get_table_model(service)

        queryset = self.build_queryset(service, table, dispatch_context, table_model)

        # If no row id is provided return the first item from the queryset
        # This is useful when we want to use filters to specifically choose one
        # row by setting the right condition
        if "row_id" not in resolved_values:
            if not queryset.exists():
                raise ServiceImproperlyConfiguredDispatchException(_("No rows found"))
            return {
                "data": queryset.first(),
                "baserow_table_model": table_model,
                "public_allowed_properties": only_field_names,
            }

        try:
            row = queryset.get(pk=resolved_values["row_id"])
            return {
                "data": row,
                "baserow_table_model": table_model,
                "public_allowed_properties": only_field_names,
            }
        except table_model.DoesNotExist:
            raise ServiceImproperlyConfiguredDispatchException(
                _(f"Row {resolved_values['row_id']} does not exist.")
            )

    def dispatch_transform(self, dispatch_data: Dict[str, Any]) -> DispatchResult:
        """
        Responsible for serializing the `dispatch_data` row.

        :param dispatch_data: The `dispatch_data` result.
        :return:
        """

        field_ids = (
            extract_field_ids_from_list(dispatch_data["public_allowed_properties"])
            if isinstance(dispatch_data["public_allowed_properties"], list)
            else None
        )

        serializer = get_row_serializer_class(
            dispatch_data["baserow_table_model"],
            RowSerializer,
            is_response=True,
            field_ids=field_ids,
            user_field_names=True,
        )

        serialized_row = self._prepare_result(
            dispatch_data["baserow_table_model"], serializer(dispatch_data["data"]).data
        )

        return DispatchResult(data=serialized_row)


class LocalBaserowUpsertRowServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    LocalBaserowTableServiceSpecificRowMixin,
    LocalBaserowTableServiceType,
):
    """
    A `LocalBaserow` service type which will create or update rows in
    the service's target table when it is used in conjunction with
    workflow actions.
    """

    type = "local_baserow_upsert_row"
    model_class = LocalBaserowUpsertRow
    dispatch_types = [DispatchTypes.ACTION]

    @property
    def allowed_fields(self):
        return (
            super().allowed_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_allowed_fields
        )

    @property
    def simple_formula_fields(self):
        return (
            super().simple_formula_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_simple_formula_fields
        )

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + ["field_mappings"]
            + LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_names
        )

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            "field_mappings": LocalBaserowTableServiceFieldMappingSerializer(
                many=True,
                required=False,
                help_text="The value to write in each field, as one mapping per field. "
                "Only mappings with `enabled` set to true are written: any other field "
                "keeps its value, or gets its default in a new row.",
            ),
            **LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_overrides,
            "row_id": FormulaSerializerField(
                help_text="The ID of the row to update.",
            ),
        }

    class SerializedDict(
        LocalBaserowTableServiceType.SerializedDict,
        LocalBaserowTableServiceSpecificRowMixin.SerializedDict,
    ):
        field_mappings: List[Dict]

    def after_update(
        self,
        instance: LocalBaserowUpsertRow,
        values: Dict,
        changes: Dict[str, Tuple],
    ):
        """
        Responsible for managing the upsert row's field mappings following
        a successful service update.

        :param instance: The updated service instance.
        :param values: The values that were passed when creating the service
            metadata.
        :param changes: A dictionary containing all changes which were made to the
            service prior to `after_update` being called.
        """

        if "field_mappings" in values and instance.table_id:
            bulk_field_mappings = []
            field_mappings = values.get("field_mappings", [])
            # The payload replaces the list. The editor sends mappings on
            # trashed fields back and undo replays them, so a trashed field of
            # the service's table is accepted.
            instance.field_mappings.all().delete()
            field_ids = {m["field_id"] for m in field_mappings if "field_id" in m}
            # Fetched in one query rather than one per mapping, and only from
            # the service's table.
            fields = {
                field.id: field
                for field in Field.objects_and_trash.filter(
                    table_id=instance.table_id, id__in=field_ids
                )
            }
            if fields and TrashHandler.item_has_a_trashed_parent(
                instance.table, check_item_also=True
            ):
                fields = {}
            # An open editor or an undo can still send a field deleted from the
            # trash since. Its mapping is dropped, but a field that still exists
            # in the workspace is refused. A field of another workspace is
            # dropped too, so the response doesn't reveal that it exists.
            not_found = field_ids - fields.keys()
            still_exist = (
                set(
                    Field.objects_and_trash.filter(
                        id__in=not_found,
                        table__database__workspace_id=instance.table.database.workspace_id,
                    ).values_list("id", flat=True)
                )
                if not_found
                else set()
            )
            for field_mapping in field_mappings:
                if "field_id" not in field_mapping:
                    raise DRFValidationError("A field mapping must have a `field_id`.")
                field = fields.get(field_mapping["field_id"])
                if field is None:
                    if field_mapping["field_id"] not in still_exist:
                        continue
                    raise DRFValidationError(
                        f"The field with id {field_mapping['field_id']} does not exist."
                    )

                bulk_field_mappings.append(
                    LocalBaserowTableServiceFieldMapping(
                        field=field,
                        service=instance,
                        enabled=field_mapping["enabled"],
                        value=field_mapping["value"],
                    )
                )
            LocalBaserowTableServiceFieldMapping.objects.bulk_create(
                bulk_field_mappings
            )

    def field_mappings_with(
        self,
        instance: LocalBaserowUpsertRow,
        values: Dict[int, BaserowFormulaObject],
        enable: bool = False,
    ) -> List[FieldMappingValues]:
        """
        The service's field mappings, mappings on trashed fields included, with
        new values for some fields, in the shape ``after_update`` takes. The update
        replaces the whole list, so a caller should hold the service lock between
        reading this and writing it back.

        :param instance: The service.
        :param values: The new value of each field, by field ID. A field the service
            doesn't map yet is added at the end, enabled.
        :param enable: Whether a field already mapped is enabled too, or keeps
            whether it was.
        :return: The mappings.
        """

        mappings = []
        for mapping in LocalBaserowTableServiceFieldMapping.objects_and_trash.filter(
            service=instance
        ):
            changed = mapping.field_id in values
            mappings.append(
                {
                    "field_id": mapping.field_id,
                    "enabled": True if changed and enable else mapping.enabled,
                    "value": values[mapping.field_id] if changed else mapping.value,
                }
            )
        mapped = {mapping["field_id"] for mapping in mappings}
        mappings.extend(
            {"field_id": field_id, "enabled": True, "value": value}
            for field_id, value in values.items()
            if field_id not in mapped
        )
        return mappings

    def export_prepared_values(self, instance: Service) -> dict[str, any]:
        values = super().export_prepared_values(instance)
        # The field mappings (each row field's value/formula) live on a related model,
        # so the base export - which only reads `allowed_fields` - misses them. Capture
        # them in the same shape `after_update` restores them from, so that changing a
        # field value can be undone/redone.
        values["field_mappings"] = [
            {
                "field_id": field_mapping.field_id,
                "enabled": field_mapping.enabled,
                "value": field_mapping.value,
            }
            for field_mapping in instance.field_mappings.all()
        ]
        return values

    def formula_generator(
        self, service: ServiceType
    ) -> Generator[str | Instance, str, None]:
        """
        A generator to iterate over all formulas related to a
        LocalBaserowTableServiceType.

        The manner in which formula fields are stored will vary for each class
        that implements LocalBaserowTableServiceType. E.g. a formula might be
        a direct attribute of the class (e.g. value) or it might be in a
        related model (e.g. field_mappings).
        """

        yield from super().formula_generator(service)

        # Return field_mapping formulas
        for field_mapping in service.field_mappings.all():
            new_formula = yield BaserowFormulaObject.to_formula(field_mapping.value)
            if new_formula is not None:
                field_mapping.value = new_formula
                yield field_mapping

    def serialize_property(
        self,
        service: LocalBaserowUpsertRow,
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

        if prop_name == "field_mappings":
            return [
                {
                    "field_id": m.field_id,
                    "value": m.value,
                    "enabled": m.enabled,
                }
                # Ordered, so that two exports of the same service are equal.
                for m in sorted(service.field_mappings.all(), key=lambda m: m.field_id)
            ]

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def _import_field_mapping_field_id(
        self, field_id: int, id_mapping: Dict[str, Any], keeps_unmapped: bool
    ) -> Optional[int]:
        """
        The id a field mapping should point at once imported.

        An unmapped field was trashed, or belongs to a table outside the copied
        scope. A duplicate keeps such a table, so it keeps its fields too.

        :param field_id: The field id the mapping was exported with.
        :param id_mapping: The id mapping dict.
        :param keeps_unmapped: Whether this import keeps unmapped references, see
            `ImportExportConfig.keeps_unmapped_references`.
        :return: The field id to point at, or None to drop the mapping.
        """

        if "database_fields" not in id_mapping:
            return field_id

        mapped_field_id = id_mapping["database_fields"].get(field_id)
        if mapped_field_id is not None or not keeps_unmapped:
            return mapped_field_id

        # `objects` excludes trashed fields, so this tells the two apart.
        return field_id if Field.objects.filter(id=field_id).exists() else None

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        Responsible for deserializing the `field_mappings`, if they're present.

        :param prop_name: the name of the property being transformed.
        :param value: the value of this property.
        :param id_mapping: the id mapping dict.
        :return: the deserialized version for this property.
        """

        if prop_name == "field_mappings":
            config = kwargs.get("import_export_config")
            keeps_unmapped = getattr(config, "keeps_unmapped_references", False)
            return [
                {
                    **item,
                    "field_id": self._import_field_mapping_field_id(
                        item["field_id"], id_mapping, keeps_unmapped
                    ),
                }
                for item in value
            ]

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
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
        Responsible for creating the service, and then if `field_mappings`
        are present, creating them in bulk.

        :param serialized_values: The serialized service data.
        :return: The newly created service instance.
        """

        field_mappings = serialized_values.pop("field_mappings", [])

        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        # Create the field mappings.
        # We don't create any field mappings if the `field_id` is `None`,
        # this will happen if we've exported a workspace's applications
        # and the field was trashed. The imported application's field mapping
        # will be skipped.
        LocalBaserowTableServiceFieldMapping.objects.bulk_create(
            [
                LocalBaserowTableServiceFieldMapping(
                    **field_mapping,
                    service=service,
                )
                for field_mapping in field_mappings
                if field_mapping["field_id"] is not None
            ]
        )

        return service

    def enhance_queryset(self, queryset):
        # Every serialized mapping reads its field for `trashed`.
        return (
            super()
            .enhance_queryset(queryset)
            .prefetch_related(
                Prefetch(
                    "field_mappings",
                    queryset=LocalBaserowTableServiceFieldMapping.objects_and_trash.select_related(
                        "field"
                    ),
                )
            )
        )

    def formulas_to_resolve(
        self, service: LocalBaserowUpsertRow
    ) -> list[FormulaToResolve]:
        """
        Returns the formula to resolve for this service.
        """

        field_mappings = (
            service.field_mappings.select_related("field")
            .exclude(field__trashed=True)
            .all()
        )
        formulas = []
        for field_mapping in field_mappings:
            formulas.append(
                FormulaToResolve(
                    # Named after the field, which, unlike the mapping's id,
                    # survives a save of the mappings and a JSON round trip.
                    f"field_{field_mapping.field_id}",
                    field_mapping.value,
                    lambda x: x,
                    f'field "{field_mapping.field.name}"',
                ),
            )

        return super().formulas_to_resolve(service) + formulas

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

    def dispatch_data(
        self,
        service: LocalBaserowUpsertRow,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Responsible for creating a new row, or updating an existing row if a row ID has
        been provided, in this `LocalBaserowUpsertRow` service's table.

        :param service: the local baserow upsert row service.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: the context used for formula resolution.
        :return: The created or updated rows.
        """

        table = service.table
        used_field_names = self.get_used_field_names(service, dispatch_context)

        acting_user = self.get_acting_user(service, dispatch_context)

        row_id: Optional[int] = resolved_values.get("row_id", None)

        row_values = {}
        enabled_field_mappings = list(
            service.field_mappings.select_related("field").filter(enabled=True)
        )
        field_mappings = [fm for fm in enabled_field_mappings if not fm.field.trashed]

        # Without an integration the service acts as the person in front of the
        # screen, so a mapping left pointing at a trashed field fails the
        # dispatch instead of being dropped, which would write the row without
        # it (ADR 006 section 5). Raised before anything is written.
        if len(field_mappings) != len(enabled_field_mappings) and (
            service.integration_id is None
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "This action writes to a field that no longer exists."
            )

        # Track the field<->mapping relationship.
        context_map = {fm.field: fm for fm in field_mappings}

        # Perform a bulk permission check on each field-mapping field.
        permission_check_results = CoreHandler().check_multiple_permissions(
            [
                PermissionCheck(
                    acting_user,
                    WriteFieldValuesOperationType.type,
                    fm.field,
                )
                for fm in field_mappings
            ],
            workspace=self.get_permission_workspace(service),
        )

        # Writable doesn't refer to the field type being writable, but rather if
        # the acting user has the correct permission.
        writable_field_mappings = []
        has_unwritable_fields = False
        for check, check_result in permission_check_results.items():
            if check_result:
                writable_field_mappings.append(context_map[check.context])
            else:
                has_unwritable_fields = True

        # Without an integration the service acts as the person in front of the
        # screen, so an unwritable field fails the dispatch instead of being
        # skipped (ADR 006 section 4). Raised before anything is written.
        if has_unwritable_fields and service.integration_id is None:
            # The names are left out: this message reaches the clicker, who may
            # have no access to the target table at all. Roles are not field
            # scoped, so naming them would say nothing the table name doesn't.
            raise PermissionDeniedDispatchException(
                "You don't have permission to write to the fields this action changes."
            )

        validated_values = {}
        for field_mapping in writable_field_mappings:
            if f"field_{field_mapping.field_id}" not in resolved_values:
                continue

            field = field_mapping.field
            field_type = field_type_registry.get_by_model(field.specific_class)

            # Determine if the field type is read only, if so, skip it. This
            # is here for defensive programming purposes, when a field is converted
            # to a read only type, the field mapping is destroyed. This check is just
            # in case a loophole is found.
            if field_type.read_only:
                continue

            resolved_value = resolved_values[f"field_{field_mapping.field_id}"]

            # Transform and validate the resolved value with the field type's DRF field.
            serializer_field = field_type.get_serializer_field(field.specific)
            try:
                # Automatically cast the resolved value to the serializer field type
                cast_function = guess_cast_function_from_response_serializer_field(
                    serializer_field, acting_user
                )

                if cast_function:
                    resolved_value = cast_function(resolved_value)
                resolved_value = serializer_field.run_validation(resolved_value)
            except ValidationError as exc:
                raise InvalidContextContentDispatchException(
                    f'Value error for field "{field.name}": {exc.message}'
                ) from exc
            except DRFValidationError as exc:
                raise InvalidContextContentDispatchException(
                    f'Value error for field "{field.name}"'
                    f": {self._get_validation_details(exc)}"
                ) from exc

            validated_values[field] = (field_type, resolved_value)

        model = table.get_model()

        # Checked first, because preparing errors reveal which link names exist.
        try:
            RowHandler().check_can_read_linked_tables(
                acting_user,
                model,
                [{f.db_column: value for f, (_, value) in validated_values.items()}],
            )
        except CannotReadLinkedTable as exc:
            raise linked_table_not_readable_dispatch_exception(exc) from exc

        # Look up the values of all the fields together. The row is written with the
        # result, so that writing it doesn't have to look them up again.
        values_by_field_id = {
            field.id: {0: value} for field, (_, value) in validated_values.items()
        }
        RowHandler().resolve_values_of_fields(
            {
                field.id: {
                    "field": field.specific,
                    "type": field_type,
                    "name": field.db_column,
                }
                for field, (field_type, _) in validated_values.items()
            },
            values_by_field_id,
        )

        for field, (field_type, _value) in validated_values.items():
            resolved_value = values_by_field_id[field.id][0]
            # Then transform and validate the resolved value for prepare value for db.
            try:
                field_type.prepare_value_for_db(field.specific, resolved_value)
                row_values[field.db_column] = resolved_value
            except ValidationError as exc:
                raise InvalidContextContentDispatchException(
                    f'Value error for field "{field.name}": {exc.message}'
                ) from exc

        if row_id is not None:
            try:
                (row,) = UpdateRowsActionType.do(
                    acting_user,
                    table,
                    rows_values=[{**row_values, "id": row_id}],
                    model=model,
                ).updated_rows
            except RowDoesNotExist as exc:
                raise ServiceImproperlyConfiguredDispatchException(
                    f"The row with id {row_id} does not exist."
                ) from exc
            except FieldDataConstraintException as exc:
                raise InvalidContextContentDispatchException(
                    f"The row with id {row_id} violates a field constraint."
                ) from exc
        else:
            try:
                (row,) = CreateRowsActionType.do(
                    user=acting_user,
                    table=table,
                    rows_values=[row_values],
                    model=model,
                )
            except CannotCreateRowsInTable as exc:
                raise ServiceImproperlyConfiguredDispatchException(
                    f"Cannot create rows in table {table.id} because "
                    "it has a data sync."
                ) from exc
            except FieldDataConstraintException as exc:
                raise InvalidContextContentDispatchException(
                    f"Cannot create rows in table {table.id} because "
                    "it violates a field constraint."
                ) from exc

        return {
            "data": row,
            "baserow_table_model": model,
            "public_formula_fields": used_field_names,
        }

    def dispatch_transform(self, dispatch_data: Dict[str, Any]) -> DispatchResult:
        """
        Responsible for serializing the `dispatch_data` row.

        :param dispatch_data: The `dispatch_data` result.
        :return:
        """

        field_ids = (
            extract_field_ids_from_list(dispatch_data["public_formula_fields"])
            if isinstance(dispatch_data["public_formula_fields"], list)
            else None
        )

        serializer = get_row_serializer_class(
            dispatch_data["baserow_table_model"],
            RowSerializer,
            is_response=True,
            field_ids=field_ids,
            user_field_names=True,
        )

        serialized_row = self._prepare_result(
            dispatch_data["baserow_table_model"], serializer(dispatch_data["data"]).data
        )

        return DispatchResult(data=serialized_row)

    def import_path(self, path, id_mapping):
        """
        Updates the field ids in the path.
        """

        # If the path length is greater or equal to one, then we have
        # the current data source formula format of row, and field.
        if len(path) >= 1:
            field_dbname, *rest = path
        else:
            # In any other scenario, we have a formula that is not a format we
            # can currently import properly, so we return the path as is.
            return path

        if field_dbname == "id":
            return path

        # Import the mapped field from the ID mapping.
        imported_field_dbname = (
            self.import_property_name(field_dbname, id_mapping) or field_dbname
        )

        return [imported_field_dbname, *rest]

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Updates the field ids in the path, similar to `import_path` method.
        """

        return self.import_path(path, id_mapping)


class LocalBaserowUpsertRowsServiceType(LocalBaserowTableServiceType):
    """
    A `LocalBaserow` service type which mutates multiple rows in the service's
    target table when it is used in conjunction with workflow actions.
    """

    dispatch_types = [DispatchTypes.ACTION]
    _returns_list = True
    rows_help_text = ""
    batch_operation_name = ""
    include_id = False

    @property
    def allowed_fields(self):
        return super().allowed_fields + ["rows"]

    @property
    def simple_formula_fields(self):
        return super().simple_formula_fields + ["rows"]

    @property
    def serializer_field_names(self):
        return super().serializer_field_names + ["rows"]

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            "rows": FormulaSerializerField(
                required=False,
                help_text=self.rows_help_text,
            ),
        }

    class SerializedDict(LocalBaserowTableServiceType.SerializedDict):
        rows: BaserowFormulaObject

    def _raise_if_batch_input_exceeds_limit(self, count: int, operation: str):
        limit = settings.INTEGRATION_LOCAL_BASEROW_BATCH_OPERATION_SIZE_LIMIT
        if count > limit:
            raise InvalidContextContentDispatchException(
                _(
                    "The %(operation)s action can process at most %(limit)s "
                    "rows at once."
                )
                % {"operation": operation, "limit": limit}
            )

    def _normalize_input_rows(self, value: Any) -> List[Dict]:
        return [ensure_object(i) for i in ensure_array(ensure_deserialized_json(value))]

    def formulas_to_resolve(
        self, service: Union[LocalBaserowCreateRows, LocalBaserowUpdateRows]
    ) -> list[FormulaToResolve]:
        return [
            FormulaToResolve(
                "rows",
                service.rows,
                self._normalize_input_rows,
                'property "Rows"',
            )
        ]

    def _normalize_rows_values(
        self,
        model: Type["GeneratedTableModel"],
        rows: List[Any],
        include_id: bool = False,
    ) -> List[Dict[str, Any]]:
        key_to_field_name = {}
        for field_obj in model._field_objects.values():
            field = field_obj["field"]
            field_name = field_obj["name"]
            key_to_field_name[field_name] = field_name
            key_to_field_name[field.name] = field_name
            key_to_field_name[field.id] = field_name
            key_to_field_name[str(field.id)] = field_name
            key_to_field_name[f"field_{field.id}"] = field_name

        normalized_rows = []
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise InvalidContextContentDispatchException(
                    f"Row {index + 1} must be an object."
                )

            normalized_row = {}
            for key, value in row.items():
                if key == "id" and include_id:
                    normalized_row["id"] = value
                    continue

                if key in ["id", "order"]:
                    continue

                field_name = key_to_field_name.get(key) or key_to_field_name.get(
                    str(key)
                )
                if field_name is None:
                    raise InvalidContextContentDispatchException(
                        f'Unknown field "{key}" on row {index + 1}.'
                    )
                normalized_row[field_name] = value

            if include_id and "id" not in normalized_row:
                raise InvalidContextContentDispatchException(
                    f'Row {index + 1} must contain an "id" property.'
                )

            normalized_rows.append(normalized_row)

        return normalized_rows

    def dispatch_data(
        self,
        service: Union[LocalBaserowCreateRows, LocalBaserowUpdateRows],
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        table = service.table
        used_field_names = self.get_used_field_names(service, dispatch_context)
        acting_user = self.get_acting_user(service, dispatch_context)

        rows = resolved_values.get("rows", [])
        if not rows:
            return {
                "data": [],
                "baserow_table_model": table.get_model(),
                "public_formula_fields": used_field_names,
            }

        self._raise_if_batch_input_exceeds_limit(len(rows), self.batch_operation_name)

        model = table.get_model()
        rows_values = self._normalize_rows_values(
            model, rows, include_id=self.include_id
        )
        # Checked first, because validation errors reveal which link names exist.
        try:
            RowHandler().check_can_read_linked_tables(acting_user, model, rows_values)
        except CannotReadLinkedTable as exc:
            raise linked_table_not_readable_dispatch_exception(exc) from exc
        self._raise_if_rows_values_are_invalid(model, rows_values)
        rows = self.dispatch_rows(service, rows_values, model, acting_user)

        return {
            "data": rows,
            "baserow_table_model": model,
            "public_formula_fields": used_field_names,
        }

    def dispatch_rows(
        self,
        service: Union[LocalBaserowCreateRows, LocalBaserowUpdateRows],
        rows_values: List[Dict[str, Any]],
        model: Type["GeneratedTableModel"],
        user: AbstractUser,
    ) -> List[Any]:
        raise NotImplementedError("Subclasses must implement dispatch_rows.")

    def _raise_if_rows_values_are_invalid(
        self,
        model: Type["GeneratedTableModel"],
        rows_values: List[Dict[str, Any]],
    ) -> None:
        _, errors = RowHandler().prepare_rows_in_bulk(
            model._field_objects,
            rows_values,
            generate_error_report=True,
        )
        if errors:
            raise InvalidContextContentDispatchException(
                self._format_rows_values_errors(model, rows_values, errors)
            )

    def _format_rows_values_errors(
        self,
        model: Type["GeneratedTableModel"],
        rows_values: List[Dict[str, Any]],
        errors: Dict[int, Dict[str, Any]],
    ) -> str:
        field_name_to_display_name = {
            field_obj["name"]: field_obj["field"].name
            for field_obj in model._field_objects.values()
        }
        row_error_messages = []
        for row_index, row_errors in errors.items():
            field_error_messages = []
            for field_name, field_errors in row_errors.items():
                display_name = field_name_to_display_name.get(field_name, field_name)
                value = rows_values[row_index].get(field_name)
                errors_as_text = ", ".join(
                    self._format_validation_error(error) for error in field_errors
                )
                field_error_messages.append(
                    f"{display_name}={value!r}: {errors_as_text}"
                )
            row_error_messages.append(
                f"- row {row_index + 1} ({'; '.join(field_error_messages)})"
            )

        return "Invalid row values:\n" + "\n".join(row_error_messages)

    def _format_validation_error(self, error: Any) -> str:
        if isinstance(error, ValidationError):
            return ", ".join(error.messages)
        return str(error)

    def dispatch_transform(self, dispatch_data: Dict[str, Any]) -> DispatchResult:
        field_ids = (
            extract_field_ids_from_list(dispatch_data["public_formula_fields"])
            if isinstance(dispatch_data["public_formula_fields"], list)
            else None
        )

        serializer = get_row_serializer_class(
            dispatch_data["baserow_table_model"],
            RowSerializer,
            is_response=True,
            field_ids=field_ids,
            user_field_names=True,
        )

        serialized_rows = self._prepare_result(
            dispatch_data["baserow_table_model"],
            {"results": serializer(dispatch_data["data"], many=True).data},
        )

        return DispatchResult(data=serialized_rows)


class LocalBaserowCreateRowsServiceType(LocalBaserowUpsertRowsServiceType):
    """
    A `LocalBaserow` service type which creates multiple rows in the service's
    target table when it is used in conjunction with workflow actions.
    """

    type = "local_baserow_create_rows"
    model_class = LocalBaserowCreateRows
    rows_help_text = "The rows to create."
    batch_operation_name = "batch create rows"

    def dispatch_rows(
        self,
        service: LocalBaserowCreateRows,
        rows_values: List[Dict[str, Any]],
        model: Type["GeneratedTableModel"],
        user: AbstractUser,
    ) -> List[Any]:
        table = service.table
        try:
            return CreateRowsActionType.do(
                user=user,
                table=table,
                rows_values=rows_values,
                model=model,
            )
        except CannotCreateRowsInTable as exc:
            raise ServiceImproperlyConfiguredDispatchException(
                f"Cannot create rows in table {table.id} because it has a data sync."
            ) from exc
        except FieldDataConstraintException as exc:
            raise InvalidContextContentDispatchException(
                f"Cannot create rows in table {table.id} because "
                "it violates a field constraint."
            ) from exc
        except CannotReadLinkedTable as exc:
            raise linked_table_not_readable_dispatch_exception(exc) from exc


class LocalBaserowUpdateRowsServiceType(LocalBaserowUpsertRowsServiceType):
    """
    A `LocalBaserow` service type which updates multiple rows in the service's
    target table when it is used in conjunction with workflow actions.
    """

    type = "local_baserow_update_rows"
    model_class = LocalBaserowUpdateRows
    rows_help_text = "The rows to update. Each row must contain an `id` property."
    batch_operation_name = "batch update rows"
    include_id = True

    def dispatch_rows(
        self,
        service: LocalBaserowUpdateRows,
        rows_values: List[Dict[str, Any]],
        model: Type["GeneratedTableModel"],
        user: AbstractUser,
    ) -> List[Any]:
        table = service.table
        try:
            return UpdateRowsActionType.do(
                user=user,
                table=table,
                rows_values=rows_values,
                model=model,
            ).updated_rows
        except RowDoesNotExist as exc:
            raise ServiceImproperlyConfiguredDispatchException(
                f"Rows with ids {exc.ids} do not exist."
            ) from exc
        except RowIdsNotUnique as exc:
            raise InvalidContextContentDispatchException(
                f"Rows with ids {exc.ids} are duplicated."
            ) from exc
        except FieldDataConstraintException as exc:
            raise InvalidContextContentDispatchException(
                f"Cannot update rows in table {table.id} because "
                "it violates a field constraint."
            ) from exc
        except CannotReadLinkedTable as exc:
            raise linked_table_not_readable_dispatch_exception(exc) from exc


class LocalBaserowDeleteRowServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    LocalBaserowTableServiceSpecificRowMixin,
    LocalBaserowTableServiceType,
):
    type = "local_baserow_delete_row"
    model_class = LocalBaserowDeleteRow
    dispatch_types = [DispatchTypes.ACTION]

    @property
    def simple_formula_fields(self):
        return (
            super().simple_formula_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_simple_formula_fields
        )

    @property
    def allowed_fields(self):
        return (
            super().allowed_fields
            + LocalBaserowTableServiceSpecificRowMixin.mixin_allowed_fields
        )

    @property
    def serializer_field_names(self):
        return (
            super().serializer_field_names
            + LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_names
        )

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            **LocalBaserowTableServiceSpecificRowMixin.mixin_serializer_field_overrides,
            "row_id": FormulaSerializerField(
                help_text="The ID of the row to delete, or a list of IDs such as "
                "`[1, 2]` to delete several.",
            ),
        }

    class SerializedDict(
        LocalBaserowTableServiceType.SerializedDict,
        LocalBaserowTableServiceSpecificRowMixin.SerializedDict,
    ):
        pass

    def formulas_to_resolve(
        self, service: LocalBaserowDeleteRow
    ) -> list[FormulaToResolve]:
        return [
            FormulaToResolve(
                "row_id",
                service.row_id,
                lambda x: self._normalize_row_ids(x),
                'property "Row ID"',
            )
        ]

    def _normalize_row_ids(self, value: Any) -> List[int]:
        if value in [None, ""]:
            return []

        parsed_value = ensure_deserialized_json(value)
        values = parsed_value if isinstance(parsed_value, list) else [parsed_value]

        row_ids = []
        for index, row_id in enumerate(values):
            if isinstance(row_id, bool):
                raise InvalidContextContentDispatchException(
                    f"Row ID {index + 1} must be a number."
                )

            try:
                row_ids.append(int(row_id))
            except (TypeError, ValueError) as exc:
                raise InvalidContextContentDispatchException(
                    f"Row ID {index + 1} must be a number."
                ) from exc

        return row_ids

    def dispatch_data(
        self,
        service: LocalBaserowDeleteRow,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        """
        Responsible for deleting a specific row if a row ID has been provided,
        in this `LocalBaserowDeleteRow` service's table.

        :param service: the local baserow delete row service.
        :param resolved_values: If the service has any formulas, this dictionary will
            contain their resolved values.
        :param dispatch_context: the context used for formula resolution.
        :return: A dictionary with `None` `data`, as a deletion has no body.
        """

        table = service.table
        row_ids: List[int] = resolved_values.get("row_id", [])
        model = table.get_model()
        acting_user = self.get_acting_user(service, dispatch_context)

        if row_ids:
            limit = settings.INTEGRATION_LOCAL_BASEROW_BATCH_OPERATION_SIZE_LIMIT
            if len(row_ids) > limit:
                raise InvalidContextContentDispatchException(
                    _(
                        "The batch delete rows action can process at most %(limit)s "
                        "rows at once."
                    )
                    % {"limit": limit}
                )

            try:
                DeleteRowsActionType.do(
                    acting_user,
                    table,
                    row_ids,
                    model=model,
                )
            except RowDoesNotExist as exc:
                raise DoesNotExist(f"Rows with ids {exc.ids} do not exist.") from exc
            except CannotDeleteRowsInTable as exc:
                raise ServiceImproperlyConfiguredDispatchException(
                    f"Cannot delete rows in table {table.id} because "
                    "it has a data sync."
                ) from exc

        return {"data": None, "baserow_table_model": model}

    def dispatch_transform(self, dispatch_data: Dict[str, Any]) -> DispatchResult:
        """
        The delete row action's `dispatch_data` will contain a `None` `data`
        value. A 204 response is not supposed to return any data, so we pass
        that `None` through to the dispatch result instead of an empty dict.

        :param dispatch_data: The `dispatch_data` result.
        :return: A dispatch result with no data, and a 204 status code.
        """

        return DispatchResult(data=dispatch_data["data"], status=204)


class LocalBaserowTableSignalTriggerServiceType(
    LocalBaserowSubjectReadableTablesMixin,
    TriggerServiceTypeMixin,
    LocalBaserowTableServiceType,
):
    signal: Signal
    events_can_be_skipped = False

    def get_event_source_id(self, service: LocalBaserowTableService) -> int | None:
        return service.table_id

    def connect(self) -> None:
        """
        Receives the Django signal this type reacts to.
        """

        self.signal.connect(self._signal_receiver)

    def disconnect(self) -> None:
        """
        Stops receiving the Django signal.
        """

        self.signal.disconnect(self._signal_receiver)

    def get_services_for_table(self, table: "Table", **kwargs):
        """Return the services watching the table through its own workspace."""
        # A service reading the table through an integration of another
        # workspace isn't dispatched.
        services = [
            service
            for service in self._get_services_to_dispatch(
                table, **kwargs
            ).select_related("integration__application")
            if self.is_table_in_integration_workspace(service, table)
        ]
        for service in services:
            # Listeners read the table per service; the event already holds it.
            service.table = table
        return services

    def _get_services_to_dispatch(self, table: "Table", **signal_kwargs):
        """
        Returns the queryset of services which should be dispatched for this signal.
        Subclasses can narrow this down (e.g. only services watching a field which
        actually changed) by overriding this method and using the signal kwargs.

        :param table: The table the signal was sent for.
        :param signal_kwargs: The remaining kwargs sent with the signal.
        :return: A queryset of `model_class` instances to dispatch.
        """

        return self.model_class.objects.filter(table=table)

    def check_sample_source(self, service: LocalBaserowTableService) -> None:
        if service.table is None:
            raise SampleEventUnavailable("The trigger watches no table yet.")
        if TrashHandler.item_has_a_trashed_parent(service.table, check_item_also=True):
            raise SampleEventUnavailable("The table the trigger watches is trashed.")

    def _get_sample_rows(
        self, service: LocalBaserowTableService, row_ids: list[int]
    ) -> QuerySet["GeneratedTableModel"]:
        """
        The rows a sample event is about, whether or not the caller may read them.

        :param service: The specific trigger service.
        :param row_ids: The rows to get, or none for the newest one.
        :raises SampleEventUnavailable: When the service watches no table, the
            table is trashed, or it lacks a row.
        :return: The rows.
        """

        self.check_sample_source(service)
        rows = service.table.get_model().objects.all().enhance_by_fields()
        rows = rows.filter(id__in=row_ids) if row_ids else rows.order_by("-id")[:1]
        if missing := set(row_ids) - {row.id for row in rows}:
            raise SampleEventUnavailable(f"The table has no row {min(missing)}.")
        if not rows:
            raise SampleEventUnavailable("The table has no rows yet. Add one first.")
        return rows

    def _signal_receiver(self, *args, **kwargs):
        transaction.on_commit(lambda: self._handle_signal(*args, **kwargs))


class LocalBaserowRowsSignalTriggerServiceType(
    LocalBaserowTableSignalTriggerServiceType
):
    _returns_list = True
    sample_event_serializer_class = LocalBaserowRowsSampleEventSerializer

    def get_event_context(
        self, service: LocalBaserowTableService, event_payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        :param service: The specific trigger service the event fired.
        :param event_payload: The payload, or one part of it.
        :return: How many rows the payload holds and the name of their table.
        """

        return {
            **super().get_event_context(service, event_payload),
            "table": service.table.name,
        }

    def _process_event(self, *args, **kwargs):
        return self.on_event(*args, **kwargs)

    def _signal_receiver(self, **kwargs):
        # Without a trigger watching the table, the rows don't have to be kept
        # until the commit. An operation writing many rows in batches would
        # otherwise hold all of them in memory until then.
        if not self._get_services_to_dispatch(**kwargs).exists():
            return
        super()._signal_receiver(**kwargs)

    def _handle_signal(
        self,
        sender,
        user: AbstractUser,
        rows: QuerySet["GeneratedTableModel"],
        table: "Table",
        model: "GeneratedTableModel",
        **kwargs,
    ):
        def get_data(service: Service):
            # Make sure we have an up to date model
            local_model = model.baserow_table.get_model()
            return self._get_rows_payload(service, local_model, rows)

        services = self.get_services_for_table(table, **kwargs)
        self._process_event(
            services,
            get_data,
            user=user,
        )

    def _get_rows_payload(
        self,
        service: LocalBaserowTableService,
        model: Type["GeneratedTableModel"],
        rows: Iterable["GeneratedTableModel"],
    ) -> dict[str, Any]:
        """
        :param service: The service the event is for.
        :param model: An up to date model for the service's table.
        :param rows: The rows of the event.
        :return: The payload of an event about the rows.
        """

        return self._prepare_result(
            model,
            {
                "results": self._serialize_signal_rows(service, model, rows),
                "has_next_page": False,
            },
        )

    def get_sample_event_payload(
        self,
        service: LocalBaserowTableService,
        sample: dict[str, Any],
        user: AbstractUser,
        subject: Subject | None,
    ) -> dict[str, Any]:
        rows = self._get_sample_rows(service, sample.get("row_ids", []))
        return self._get_rows_payload(service, rows.model, rows)

    def _serialize_signal_rows(self, service, local_model, rows) -> List[Dict]:
        """
        Serializes the rows carried by the signal into the dispatched `results`.
        By default every field of the row is included; subclasses can narrow this
        down (e.g. to only the field the service is watching).

        :param service: The service being dispatched.
        :param local_model: An up to date model for the service's table.
        :param rows: The rows carried by the signal.
        :return: A list of serialized rows.
        """

        serializer = get_row_serializer_class(
            local_model, RowSerializer, is_response=True, user_field_names=True
        )
        return serializer(rows, many=True).data

    def import_context_path(
        self, path: List[str], id_mapping: Dict[int, int], **kwargs
    ):
        """
        Updates the field ids in the path, similar to `import_path` method.
        """

        return self.import_path(path, id_mapping)

    def import_path(self, path, id_mapping):
        """
        Import Local Baserow signal service types paths.
        """

        # If we receive:
        # {previousNodeId}.{rowIndex}.{fieldName}, or
        # {previousNodeId}.{rowIndex}.{fieldName}.{fieldValueIndex}.{value}
        #   (e.g. a `link_row`)
        # then pluck out the row index / field name and use it.
        if len(path) >= 2:
            index, field_dbname, *rest = path
        else:
            # In any other scenario, we have a formula that is not a format we
            # can currently import properly, so we return the path as is.
            return path

        # When this is the case, do not attempt to import the formula.
        if not str(field_dbname).startswith("field_"):
            return path

        # Apply the mapping in case it is present for this field
        imported_field_dbname = (
            self.import_property_name(field_dbname, id_mapping) or field_dbname
        )

        return [index, imported_field_dbname, *rest]


class LocalBaserowRowsCreatedTriggerServiceType(
    LocalBaserowRowsSignalTriggerServiceType
):
    signal = rows_created
    type = "local_baserow_rows_created"
    model_class = LocalBaserowRowsCreated


class LocalBaserowRowsUpdatedTriggerServiceType(
    LocalBaserowRowsSignalTriggerServiceType
):
    signal = rows_updated
    type = "local_baserow_rows_updated"
    model_class = LocalBaserowRowsUpdated


class LocalBaserowRowsDeletedTriggerServiceType(
    LocalBaserowRowsSignalTriggerServiceType
):
    signal = rows_deleted
    type = "local_baserow_rows_deleted"
    model_class = LocalBaserowRowsDeleted


class LocalBaserowFieldsUpdatedTriggerServiceType(
    LocalBaserowRowsSignalTriggerServiceType
):
    """
    Like `LocalBaserowRowsUpdatedTriggerServiceType`, this service listens to the
    `rows_updated` signal, but it only dispatches when one of the watched
    `fields` is among the fields that actually changed (`updated_field_ids`).
    This lets users avoid recursive trigger loops by watching specific fields.
    """

    signal = rows_updated
    type = "local_baserow_fields_updated"
    model_class = LocalBaserowFieldsUpdated

    # `fields` is a many-to-many relation, so it cannot be set through
    # `allowed_fields` (Django forbids direct assignment of m2m). Instead it is
    # set from the `field_ids` value in `after_create` / `after_update`.

    @property
    def serializer_field_names(self):
        return super().serializer_field_names + ["field_ids"]

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            "field_ids": serializers.ListField(
                child=serializers.IntegerField(),
                required=False,
                help_text="The ids of the fields whose change triggers the workflow.",
            ),
        }

    class SerializedDict(LocalBaserowRowsSignalTriggerServiceType.SerializedDict):
        field_ids: List[int]

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).prefetch_related("fields")

    def generate_schema(
        self,
        service: LocalBaserowFieldsUpdated,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Like `LocalBaserowTableServiceType.generate_schema`, this returns a list
        (array) schema, but it only exposes the watched `fields` (alongside the
        row `id`) instead of every field in the table.

        :param service: A `LocalBaserowFieldsUpdated` instance.
        :param allowed_fields: The properties which are allowed to be included in
            the generated schema.
        :return: A schema dictionary, or None if no `table` or `fields` are set.
        """

        field_ids = service.field_ids
        if service.table_id is None or not field_ids:
            return None

        # Reuse the cached, fully-built table properties and then narrow them down
        # to just the row `id` and the watched fields.
        properties = self.get_table_properties(service)

        watched_field_keys = {"id", *(f"field_{field_id}" for field_id in field_ids)}
        properties = {
            field: value
            for field, value in properties.items()
            if field in watched_field_keys
        }

        if allowed_fields is not None:
            allowed_fields = set(allowed_fields)
            properties = {
                field: value
                for field, value in properties.items()
                if field in allowed_fields
            }

        return self.get_schema_for_return_type(service, properties)

    def _get_services_to_dispatch(
        self, table: "Table", updated_field_ids=None, **signal_kwargs
    ):
        # Dispatch services where *any* watched field actually changed. When no
        # field is configured, the service never matches.
        return (
            super()
            ._get_services_to_dispatch(table, **signal_kwargs)
            .filter(fields__in=updated_field_ids or [])
            .distinct()
        )

    def _process_event(self, services, *args, **kwargs):
        # Unlike the other row signal triggers, this trigger should stay quiet
        # when no service's watched field changed, to avoid recursive loops.
        if not services:
            return None
        return super()._process_event(services, *args, **kwargs)

    def _serialize_signal_rows(self, service, local_model, rows) -> List[Dict]:
        # Only expose the watched fields (and the row id), so the dispatched data
        # matches the schema generated by `generate_schema`.
        watched_fields = list(service.fields.all())
        serializer = get_row_serializer_class(
            local_model,
            RowSerializer,
            is_response=True,
            user_field_names=True,
            field_ids=[field.id for field in watched_fields],
        )
        field_names = [field.name for field in watched_fields]
        return [
            {"id": row["id"], **{name: row.get(name) for name in field_names}}
            for row in serializer(rows, many=True).data
        ]

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[ServiceSubClass] = None,
    ) -> Dict[str, Any]:
        """
        Validate that the watched `fields` belong to the service's table, and
        reset them if the table changed.
        """

        values = super().prepare_values(values, user, instance)

        if "table" in values and "field_ids" not in values:
            # Reset the watched fields if the table has changed.
            if instance and instance.table_id and instance.table != values["table"]:
                values["field_ids"] = []

        if "field_ids" in values:
            # Validate against the `table` in the user-provided `values`,
            # otherwise validate against the persisted `instance.table`.
            table_to_validate = values.get("table", getattr(instance, "table", None))
            validated_field_ids = []
            for field_id in values["field_ids"] or []:
                field = FieldHandler().get_field(field_id)
                if table_to_validate is None or field.table_id != table_to_validate.id:
                    raise DRFValidationError(
                        detail=f"The field with ID {field_id} is not "
                        "related to the given table.",
                        code="invalid_field",
                    )
                validated_field_ids.append(field.id)
            values["field_ids"] = validated_field_ids

        return values

    def after_create(self, instance: LocalBaserowFieldsUpdated, values: Dict):
        super().after_create(instance, values)
        if "field_ids" in values:
            instance.fields.set(values["field_ids"])

    def after_update(
        self, instance: LocalBaserowFieldsUpdated, values: Dict, changes: Dict
    ):
        super().after_update(instance, values, changes)
        if "field_ids" in values:
            instance.fields.set(values["field_ids"])

    def export_prepared_values(self, instance: Service) -> dict[str, any]:
        values = super().export_prepared_values(instance)
        values["field_ids"] = instance.field_ids
        return values

    def serialize_property(
        self,
        service: LocalBaserowFieldsUpdated,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        if prop_name == "field_ids":
            return service.field_ids

        return super().serialize_property(
            service,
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
    ):
        if prop_name == "field_ids":
            database_fields = id_mapping.get("database_fields", {})
            # Remap each field id like the filters do; also skip fields that were
            # trashed during export.
            return [
                new_field_id
                for field_id in value
                if (
                    new_field_id := import_refinement_field_id(
                        field_id, id_mapping, kwargs.get("import_export_config")
                    )
                )
                is not None
                and (not database_fields or field_id in database_fields)
            ]

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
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
        # `field_ids` is a m2m relation which can only be set after the service
        # exists, so we pop it before creating the instance and set it after.
        field_ids = serialized_values.pop("field_ids", [])

        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        if field_ids:
            service.fields.set(field_ids)

        return service
