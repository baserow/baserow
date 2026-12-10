from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from functools import cached_property
from itertools import chain
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    Iterable,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
    cast,
)

from django import db
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import connection, router, transaction
from django.db.models import Field as DjangoField
from django.db.models import Model, Q, QuerySet, Window
from django.db.models.expressions import RawSQL
from django.db.models.fields.related import ForeignKey, ManyToManyField
from django.db.models.functions import RowNumber
from django.utils.encoding import force_str

from celery.utils import chunks
from opentelemetry import metrics, trace

from baserow.contrib.database.field_rules.handlers import FieldRuleHandler
from baserow.contrib.database.fields.dependencies.handler import FieldDependencyHandler
from baserow.contrib.database.fields.dependencies.update_collector import (
    DependantRowsUpdate,
    DependencyContext,
    FieldUpdateCollector,
    merge_dependant_rows_updates,
)
from baserow.contrib.database.fields.exceptions import (
    FieldDataConstraintException,
    FieldNotInTable,
    IncompatibleField,
)
from baserow.contrib.database.fields.field_cache import FieldCache
from baserow.contrib.database.fields.fields import BaserowExpressionField
from baserow.contrib.database.fields.operations import WriteFieldValuesOperationType
from baserow.contrib.database.fields.registries import FieldType, field_type_registry
from baserow.contrib.database.fields.utils import get_field_id_from_field_key
from baserow.contrib.database.search.handler import SearchHandler
from baserow.contrib.database.table.constants import (
    CREATED_BY_COLUMN_NAME,
    LAST_MODIFIED_BY_COLUMN_NAME,
)
from baserow.contrib.database.table.models import (
    FieldObject,
    GeneratedTableModel,
    Table,
)
from baserow.contrib.database.table.operations import (
    CreateRowDatabaseTableOperationType,
    ImportRowsDatabaseTableOperationType,
    ListRowsDatabaseTableOperationType,
)
from baserow.contrib.database.table.signals import table_updated
from baserow.contrib.database.trash.models import TrashedRows
from baserow.contrib.database.views.operations import (
    CreateViewRowOperationType,
    DeleteViewRowOperationType,
    ListViewRowsOperationType,
    MoveViewRowOperationType,
    ReadViewRowOperationType,
    RestoreViewRowOperationType,
    UpdateViewRowOperationType,
)
from baserow.contrib.database.views.registries import view_ownership_type_registry
from baserow.contrib.database.views.utils import get_visible_field_ids
from baserow.core.db import (
    get_highest_order_of_queryset,
    get_unique_orders_before_item,
    recalculate_full_orders,
)
from baserow.core.exceptions import (
    CannotCalculateIntermediateOrder,
    PermissionDenied,
)
from baserow.core.handler import CoreHandler
from baserow.core.psycopg import is_index_row_size_error, is_unique_violation_error, sql
from baserow.core.registries import OperationType
from baserow.core.telemetry.utils import baserow_trace, baserow_trace_handler
from baserow.core.trash.handler import TrashHandler
from baserow.core.trash.registries import trash_item_type_registry
from baserow.core.types import PermissionCheck
from baserow.core.utils import Progress, get_non_unique_values, grouper

from .constants import ROW_IMPORT_CREATION, ROW_IMPORT_VALIDATION
from .error_report import RowErrorReport
from .exceptions import (
    CannotReadLinkedTable,
    FieldsNotWritable,
    InvalidRowLength,
    LinkedRowsNotVisibleInView,
    RowDoesNotExist,
    RowIdsNotUnique,
)
from .operations import (
    DeleteDatabaseRowOperationType,
    MoveRowDatabaseRowOperationType,
    ReadDatabaseRowOperationType,
    RestoreDatabaseRowOperationType,
    UpdateDatabaseRowOperationType,
)
from .signals import (
    before_rows_create,
    before_rows_delete,
    before_rows_update,
    dependant_rows_updated,
    row_orders_recalculated,
    rows_created,
    rows_deleted,
    rows_updated,
)
from .types import (
    CreatedRowsData,
    FieldsMetadata,
    FileImportConfiguration,
    GeneratedTableModelForUpdate,
    RowId,
    RowsForUpdate,
    UpdatedRowsData,
)


def user_for_row_audit_columns(actor):
    """Return a real user for generated-table user foreign keys."""

    return actor if isinstance(actor, AbstractUser) and actor.id else None


if TYPE_CHECKING:
    from django.db.backends.utils import CursorWrapper

    from baserow.contrib.database.fields.models import Field
    from baserow.contrib.database.views.models import View

tracer = trace.get_tracer(__name__)

BATCH_SIZE = 1024
LARGE_IMPORT_SEARCH_UPDATE_MIN_CHANGED_ROWS = 10_000
LARGE_IMPORT_SEARCH_UPDATE_THRESHOLD = 0.5

meter = metrics.get_meter(__name__)
rows_created_counter = meter.create_counter(
    "baserow.rows_created",
    unit="1",
    description="The number of rows created in user tables.",
)
rows_updated_counter = meter.create_counter(
    "baserow.rows_updated",
    unit="1",
    description="The number of rows updated in user tables.",
)
rows_deleted_counter = meter.create_counter(
    "baserow.rows_deleted",
    unit="1",
    description="The number of rows deleted in user tables.",
)


def serialize_errors_recursive(error):
    if isinstance(error, dict):
        return {
            key: serialize_errors_recursive(errors) for key, errors in error.items()
        }
    elif isinstance(error, list):
        return [serialize_errors_recursive(errors) for errors in error]
    else:
        if isinstance(error, ValidationError):
            return {"error": error.message, "code": error.code}
        if isinstance(error, Exception):
            return {"error": force_str(error), "code": "unknown_error"}
        return error


def prepare_field_errors(field_errors):
    """
    Here we update the index generated by the call of the create_rows method because
    that method received only valid rows so the index might be incorrect.
    """

    if not field_errors:
        return None

    return {
        field: serialize_errors_recursive(errs) for field, errs in field_errors.items()
    }


class RowM2MChangeTracker:
    def __init__(self):
        self._deleted_m2m_rels: Dict[
            str, Dict["DjangoField", Dict[GeneratedTableModel, Set[int]]]
        ] = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
        self._created_m2m_rels: Dict[
            str, Dict["DjangoField", Dict[GeneratedTableModel, Set[int]]]
        ] = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))

    def track_m2m_update_for_field_and_row(
        self,
        field: "DjangoField",
        field_name: str,
        row: GeneratedTableModel,
        new_values: Iterable[int],
    ):
        field_type = field_type_registry.get_by_model(field)
        if field_type.is_many_to_many_field:
            # Uses the existing prefetch cache and so doesn't run queries.
            m2m_rels_before_update = {r.id for r in getattr(row, field_name).all()}
            set_of_new_values = set(new_values)
            self._deleted_m2m_rels[field_type.type][field][row] = (
                m2m_rels_before_update - set_of_new_values
            )
            self._created_m2m_rels[field_type.type][field][row] = (
                set_of_new_values - m2m_rels_before_update
            )

    def track_m2m_created_for_new_row(
        self,
        row: GeneratedTableModel,
        field: "DjangoField",
        new_values: Iterable[Union[int, Model]],
    ):
        field_type = field_type_registry.get_by_model(field)
        if new_values and isinstance(new_values[0], Model):
            new_values = [v.id for v in new_values]
        if field_type.is_many_to_many_field:
            self._created_m2m_rels[field_type.type][field][row] = set(new_values)

    def get_deleted_m2m_rels_per_field_id_for_type(
        self, field_type: str
    ) -> Dict[int, Set[int]]:
        return self._deleted_m2m_rels[field_type]

    def get_created_m2m_rels_per_field_for_type(
        self, field_type
    ) -> Dict["DjangoField", Dict[GeneratedTableModel, Set[int]]]:
        return self._created_m2m_rels[field_type]

    def get_deleted_link_row_rels_for_update_collector(
        self,
    ) -> Dict[int, Set[int]]:
        from baserow.contrib.database.fields.field_types import LinkRowFieldType

        return {
            field.id: set().union(*list(deleted_rels_per_row.values()))
            for field, deleted_rels_per_row in self._deleted_m2m_rels[
                LinkRowFieldType.type
            ].items()
        }


@baserow_trace_handler
class RowHandler:
    def _should_use_full_field_search_update_for_import(
        self,
        changed_rows: int,
        model: GeneratedTableModel,
    ) -> bool:
        if changed_rows > LARGE_IMPORT_SEARCH_UPDATE_MIN_CHANGED_ROWS:
            return True

        existing_row_count = model.objects.count()
        return changed_rows >= (
            existing_row_count * LARGE_IMPORT_SEARCH_UPDATE_THRESHOLD
        )

    def prepare_values(self, fields, values):
        """
        Prepares a set of values so that they can be created or updated in the database.
        It will check if the value can actually be set and prepares the value based on
        the field type.

        :param fields: The returned fields object from the get_model method.
        :type fields: dict
        :param values: The values that need to be prepared with the field id or the
            string 'field_{id}' as key.
        :type values: dict
        :return: The prepared values with the field name as key.
        :rtype: dict
        """

        return {
            field["name"]: field["type"].prepare_value_for_db(
                field["field"],
                values[field_id] if field_id in values else values[field["name"]],
            )
            for field_id, field in fields.items()
            if field_id in values or field["name"] in values
        }

    def prepare_values_with_defaults(
        self, field_objects: Dict[int, FieldObject], rows_values: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Iterate over the rows and add the default values for the fields that are not
        present in the row values and have a default value. This is used when creating
        new rows, but it shouldn't be used when updating rows because it will override
        the values that are already set.

        :param field_objects: The field objects for a model.
        :param rows_values: The rows and their values that need to be prepared. Note
            that it will be modified in place.
        :return: The prepared values for all rows in the same structure as it was
        """

        for row_value in rows_values:
            for field_obj in field_objects.values():
                field_name = field_obj["name"]
                field_type = field_obj["type"]
                field = field_obj["field"]
                if field_name not in row_value:
                    default_value = field_type.get_default_value(field)
                    if default_value is not None:
                        row_value[field_name] = default_value
        return rows_values

    def prepare_rows_in_bulk(
        self,
        field_objects: Dict[int, FieldObject],
        rows_values: List[Dict[str, Any]],
        generate_error_report: bool = False,
    ) -> Tuple[List[Dict[str, Any]], Dict[int, Dict[str, Any]]]:
        """
        Prepares a set of values in bulk for all rows so that they can be created or
        updated in the database. It will check if the values can actually be set and
        prepares them based on their field type.

        :param field_objects: The returned fields object from the get_model method.
        :param rows_values: The rows and their values that need to be prepared.
        :param generate_error_report: If set to True, the method will return an
            object that contains information about the errors that
            occurred during the rows preparation.
        :return: The prepared values for all rows in the same structure as it was
            passed in.
        """

        field_ids = {}
        prepared_values_by_field = defaultdict(dict)

        # organize values by field name
        for index, row_value in enumerate(rows_values):
            for field_id, field_obj in field_objects.items():
                field_name = field_obj["name"]
                field_type = field_obj["type"]
                field = field_obj["field"]
                field_ids[field_name] = field_id
                if field_name in row_value:
                    prepared_values_by_field[field_name][index] = row_value[field_name]

        # bulk-prepare values per field
        for field_name, batch_values in prepared_values_by_field.items():
            field_obj = field_objects[field_ids[field_name]]
            field_type = field_obj["type"]
            field = field_obj["field"]
            prepared_values_by_field[field_name] = (
                field_type.prepare_value_for_db_in_bulk(
                    field, batch_values, continue_on_error=generate_error_report
                )
            )

        # replace original values to keep ordering
        prepared_rows = []
        failing_rows = {}
        for index, row_value in enumerate(rows_values):
            new_values = deepcopy(row_value)
            row_errors = {}
            for field_id, field_obj in field_objects.items():
                field_name = field_obj["name"]
                if field_name in row_value:
                    prepared_value = prepared_values_by_field[field_name][index]
                    if isinstance(prepared_value, Exception):
                        row_errors[field_name] = [prepared_value]
                    else:
                        new_values[field_name] = prepared_value
            if not row_errors:
                prepared_rows.append(new_values)
            else:
                failing_rows[index] = row_errors

        return prepared_rows, failing_rows

    def extract_field_ids_from_keys(self, keys: List[str]) -> List[int]:
        """
        Extracts the field ids from a list of field names.
        For example keys like 'field_2', '3', 4 will be seen ass field ids.

        :param keys: The list of field names.
        :return: A list containing the field ids as integers.
        """

        ids = [get_field_id_from_field_key(v) for v in keys]
        return [_id for _id in ids if _id is not None]

    def extract_field_ids_from_dict(self, values: Dict[str, Any]) -> List[int]:
        """
        Extracts the field ids from a dict containing the values that need to
        updated. For example keys like 'field_2', '3', 4 will be seen ass field ids.

        :param values: The values where to extract the fields ids from.
        :return: A list containing the field ids as integers.
        """

        return self.extract_field_ids_from_keys(values.keys())

    def get_internal_values_for_fields(
        self,
        row: GeneratedTableModel,
        updated_field_ids: Set[int],
    ) -> Dict[str, Any]:
        """
        Gets the current values of the row before the update.

        :param row: The row instance.
        :param updated_field_ids: The fields ids that need to be exported.
        :return: The current values of the row before the update.
        """

        values = {}
        for field_id in updated_field_ids:
            field_object = row.get_field_object_by_id(field_id, include_trash=True)
            field_type = field_object["type"]
            if field_type.read_only:
                continue
            field_name = field_object["name"]
            field_value = field_type.get_internal_value_from_db(row, field_name)
            values[field_name] = field_value
        return values

    def extract_manytomany_values(
        self, values: Dict[str, Any], model: "GeneratedTableModel"
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """
        Split the row values and the many_to_many values from the prepared
        values because they need to be created and updated in a different way
        compared to a regular value.

        :param values: The values where to extract the manytomany values from.
        :param model: The model containing the fields. The key, which is also
            the field name, is used to check in the model if the value is a
            ManyToMany value.
        :return: The row_values without the manytomany values and the manytomany
            values in another dict.
        """

        manytomany_values = {}
        row_values = {}

        for name, value in values.items():
            model_field = model._meta.get_field(name)
            if isinstance(model_field, ManyToManyField):
                manytomany_values[name] = values[name]
            else:
                row_values[name] = value

        return row_values, manytomany_values

    def get_unique_orders_before_row(
        self,
        before_row: Optional[GeneratedTableModel],
        model: Type[GeneratedTableModel],
        amount: int = 1,
    ) -> List[Decimal]:
        """
        Calculates a list of unique decimal orders that can safely be used before the
        provided `before_row` or at the end of the table, depending on whether the
        `before_row` value is provided.

        Note that this method can trigger an update of all the rows in the table in
        the event all the orders must be recalculated.

        :param before_row: The row instance where the before orders must be
            calculated for. If `None`, then it's assumed that the orders are for
            the end of the table.
        :param model: The model of the related table
        :param amount: The number of orders that must be requested. Can be higher if
            multiple rows are inserted or moved.
        :return: A list of decimals containing safe to use orders in order.
        """

        queryset = model.objects

        if before_row:
            try:
                return get_unique_orders_before_item(
                    before_row, queryset, amount=amount
                )
            except CannotCalculateIntermediateOrder:
                # If the `find_intermediate_order` fails with a
                # `CannotCalculateIntermediateOrder`, it means that it's not possible
                # calculate an intermediate fraction. Therefore, must reset all the
                # orders of the table (while respecting their original order),
                # so that we can then can find the fraction any many more after.
                self.recalculate_row_orders(model.baserow_table, model)
                # Refresh the row element as its order might have changed
                before_row.refresh_from_db()
                return get_unique_orders_before_item(
                    before_row, queryset, amount=amount
                )
        else:
            # If no `before` is provided, we can just find the highest value and
            # add one to it.
            return get_highest_order_of_queryset(queryset, amount=amount)

    def get_row(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        model: Optional[Type[GeneratedTableModel]] = None,
        base_queryset: Optional[QuerySet] = None,
        view: Optional["View"] = None,
    ) -> GeneratedTableModel:
        """
        Fetches a single row from the provided table.

        :param user: The user of whose behalf the row is requested.
        :param table: The table where the row must be fetched from.
        :param row_id: The id of the row that must be fetched.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param base_queryset: A queryset that can be used to already pre-filter
            the results.
        :param view: Optionally provide view, if the row is fetched in the view.
            This can result in different permissions checks.
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        :return: The requested row instance.
        """

        self._check_permissions_with_view_fallback(
            ReadDatabaseRowOperationType.type,
            ReadViewRowOperationType.type,
            user,
            table,
            view,
            [row_id],
        )

        if model is None:
            model = table.get_model()

        if base_queryset is None:
            base_queryset = model.objects

        try:
            row = base_queryset.get(id=row_id)
        except model.DoesNotExist:
            raise RowDoesNotExist(row_id)

        return row

    def get_adjacent_row(
        self,
        table_model,
        row_id,
        previous=False,
        view=None,
        search=None,
        search_mode=None,
        *,
        hidden_field_ids,
    ):
        """
        Fetches the adjacent row of the provided row in the provided table. By default,
        the next row is fetched, but this can be changed by setting `previous` to True.
        If a view is provided, the adjacent row will be fetched based on the ordering
        and filtering of the view. If a search is provided, the adjacent row will be
        fetched based on the search results. If no view or search is provided, the
        adjacent row will be fetched based on the table's ordering.

        :param table_model: The model of the table where the row must be fetched from.
        :param row_id: The id of the row where the adjacent row must be fetched from.
        :param previous: If the previous row should be fetched.
        :param view: The view that was used to fetch the row. If provided, the adjacent
            row will be fetched based on the ordering and filtering of the view.
        :param search: The search query that was used to fetch the row. If provided,
            the adjacent row will be fetched based on the search results.
        :param search_mode: The search mode that was used to fetch the row. If
            provided, the adjacent row will be fetched based on the search results.
        :param hidden_field_ids: Fields hidden from the user, which are neither
            searched nor used to order the rows.
        :return: The adjacent row instance if any, None otherwise.
        """

        from baserow.contrib.database.views.handler import ViewHandler

        allowed_field_ids = get_visible_field_ids(table_model, hidden_field_ids)
        if view is not None:
            queryset = ViewHandler().get_queryset(
                None,
                view,
                model=table_model,
                only_sort_by_field_ids=allowed_field_ids,
            )
        else:
            queryset = table_model.objects.all().enhance_by_fields()

        if search is not None:
            queryset = queryset.search_all_fields(
                search, allowed_field_ids, search_mode=search_mode
            )

        return self.get_adjacent_row_in_queryset(queryset, row_id, previous=previous)

    def get_adjacent_row_in_queryset(self, queryset, row_id, previous=False):
        """
        Fetches the adjacent row of the provided row in the provided queryset. By
        default, the next row is fetched, but this can be changed by setting `previous`
        to True.

        :param queryset: The queryset that was used to fetch the row. This should
            contain all the orders, annotations, filters that were used when fetching
            the row.
        :param row_id: The id of the row where the adjacent row must be fetched from.
        :param previous: If the previous row should be fetched.
        :return: The adjacent row.
        :raise RowDoesNotExist: When the row with the provided id does not exist.
        """

        table_model = queryset.model
        try:
            row = queryset.get(pk=row_id)
        except table_model.DoesNotExist:
            raise RowDoesNotExist(row_id)

        order_bys = queryset.query.order_by or table_model._meta.ordering
        queryset_with_row_nr = queryset.annotate(
            row_nr=Window(expression=RowNumber(), order_by=order_bys)
        ).values("id", "row_nr")

        sql, params = queryset_with_row_nr.query.get_compiler(
            connection=connection
        ).as_sql()

        adjacent_id_subquery = f"""
            WITH ordered AS ({sql})
            SELECT id FROM ordered
            WHERE row_nr = (SELECT row_nr FROM ordered WHERE id = %s)
            {"-" if previous else "+"} 1
        """  # noqa: S608

        return table_model.objects.filter(
            id=RawSQL(adjacent_id_subquery, (*params, row.id))  # nosec B611
        ).first()

    def get_row_for_update(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        enhance_by_fields: bool = False,
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        base_queryset: Optional[QuerySet] = None,
    ) -> GeneratedTableModelForUpdate:
        """
        Fetches a single row from the provided table and lock it for update.

        :param user: The user of whose behalf the row is requested.
        :param table: The table where the row must be fetched from.
        :param row_id: The id of the row that must be fetched.
        :param enhance_by_fields: Enhances the queryset based on the
            `enhance_queryset` for each field in the table.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the row is fetched in the view.
            This can result in different permissions checks.
        :param base_queryset: Optionally fetch the row from this queryset, preserving
            its annotations while applying the usual locking and permissions.
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        :return: The requested row instance.
        """

        if model is None:
            model = table.get_model()

        if base_queryset is None:
            base_queryset = model.objects.all()
        base_queryset = base_queryset.select_for_update(of=("self",))
        if enhance_by_fields:
            base_queryset = base_queryset.enhance_by_fields()

        row = self.get_row(
            user,
            table,
            row_id,
            model=model,
            base_queryset=base_queryset,
            view=view,
        )

        return cast(GeneratedTableModelForUpdate, row)

    def get_row_names(
        self, table: "Table", row_ids: List[int], model: "GeneratedTableModel" = None
    ) -> Dict[str, str]:
        """
        Returns the row names for all row ids specified in `row_ids` parameter from
        the given table.

        :param table: The table where the rows must be fetched from.
        :param row_ids: The id of the rows that must be fetched.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :return: A dict of the requested rows names. The key are the row ids and the
            values are the row names.
        """

        if not model:
            primary_field = table.field_set.get(primary=True)
            model = table.get_model(
                field_ids=[], fields=[primary_field], add_dependencies=False
            )

        queryset = model.objects.filter(pk__in=row_ids).enhance_by_fields()

        return {row.id: str(row) for row in queryset}

    # noinspection PyMethodMayBeStatic
    def has_row(self, user, table, row_id, raise_error=False, model=None, view=None):
        """
        Checks if a row with the given id exists and is not trashed in the table.

        This method is preferred over using get_row when you do not actually need to
        access any values of the row as it will not construct a full model but instead
        do a much more efficient query to check only if the row exists or not.

        :param user: The user of whose behalf the row is being checked.
        :param table: The table where the row must be checked in.
        :param row_id: The id of the row that must be checked.
        :param raise_error: Whether or not to raise an Exception if the row does not
            exist or just return a boolean instead.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the row is checked in the view.
            This can result in different permissions checks.
        :raises RowDoesNotExist: When the row with the provided id does not exist
            and raise_error is set to True.
        :raises UserNotInWorkspace: If the user does not belong to the workspace.
        :return: If raise_error is False then a boolean indicating if the row does or
            does not exist.
        """

        self._check_permissions_with_view_fallback(
            ReadDatabaseRowOperationType.type,
            ReadViewRowOperationType.type,
            user,
            table,
            view,
            [row_id],
        )

        if model is None:
            model = table.get_model(field_ids=[])

        row_exists = model.objects.filter(id=row_id).exists()
        if not row_exists and raise_error:
            raise RowDoesNotExist(row_id)
        else:
            return row_exists

    def _check_permissions_with_view_fallback(
        self,
        table_operation: OperationType,
        view_operation: OperationType,
        user: AbstractUser,
        table: Table,
        view: Optional["View"],
        row_ids: Optional[List[int]] = None,
    ):
        """
        Checks if the user has permission to the provided table object. If not, it will
        fall back to the view permissions, if the view ownership type allows modifying
        rows, the check if it has permissions to the view.

        :param table_operation: The permission on table level to check. If this check
            passes, then no exception will be raised.
        :param view_operation: The permission on view level to check.  If this both
            this check succeed and the view ownership type allows modifying rows, then
            no exception will be raised.
        :param user: The user on whose behalf the permissions are checked.
        :param table: The table where to check the permissions for.
        :param view: Optionally provide the view where to check permissions for as
            fallback.
        :param row_ids: Optionally the row ids that are modified.
        :raises PermissionDenied: If the user does not have access to both the table
            and view.
        :return:
        """

        from baserow.contrib.database.views.utils import (
            check_permissions_with_view_fallback,
        )

        check_permissions_with_view_fallback(
            table_operation, view_operation, user, table, view, row_ids
        )

    def create_row(
        self,
        user: AbstractUser,
        table: Table,
        values: Optional[Dict[str, Any]] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        before_row: Optional[GeneratedTableModel] = None,
        view: Optional["View"] = None,
        user_field_names: bool = False,
        values_already_prepared: bool = False,
        send_webhook_events: bool = True,
    ) -> GeneratedTableModel:
        """
        Creates a new row for a given table with the provided values if the user
        belongs to the related workspace. It also calls the rows_created signal.

        :param user: The user of whose behalf the row is created.
        :param table: The table for which to create a row for.
        :param values: The values that must be set upon creating the row. The keys must
            be the field ids.
        :param model: If a model is already generated it can be provided here to avoid
            having to generate the model again.
        :param before_row: If provided the new row will be placed right before that row
            instance.
        :param view: Optionally provide view, if the row is created in the view.
            This can result in different permissions checks.
        :param user_field_names: Whether or not the values are keyed by the internal
            Baserow field name (field_1,field_2 etc) or by the user field names.
        :param values_already_prepared: Whether or not the values are already sanitized
            and validated for every field and can be used directly by the handler
            without any further check.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :return: The created row instance.
        """

        if model is None:
            model = table.get_model()

        self._check_permissions_with_view_fallback(
            CreateRowDatabaseTableOperationType.type,
            CreateViewRowOperationType.type,
            user,
            table,
            view,
        )

        if not values:
            values = {}

        # Map user field names to internal field keys before permission checks
        # so that hidden-field and write-permission checks can identify field IDs.
        if user_field_names:
            values = self.map_user_field_name_dict_to_internal(
                model._field_objects, values
            )
            user_field_names = False

        self._raise_if_values_contain_hidden_fields(user, view, [values])
        self._check_write_fields_values_permissions(user, model, [values])
        # View default values are applied for fields not explicitly provided by the
        # user. View defaults take priority over field-level defaults.
        self._check_linked_tables_and_apply_view_defaults(user, model, [values], view)

        return self.force_create_row(
            user,
            table,
            values,
            model,
            before_row,
            user_field_names,
            values_already_prepared=values_already_prepared,
            send_webhook_events=send_webhook_events,
        )

    def force_create_row(
        self,
        user: AbstractUser,
        table: Table,
        values: Optional[Dict[str, Any]] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        before: Optional[GeneratedTableModel] = None,
        user_field_names: bool = False,
        values_already_prepared: bool = False,
        send_webhook_events: bool = True,
    ):
        """
        Creates a new row for a given table with the provided values.

        :param user: The user of whose behalf the row is created. It might be None if
            the row is created by an anonymous user (i.e. submitting a form).
        :param table: The table for which to create a row for.
        :param values: The values that must be set upon creating the row. The keys must
            be the field ids.
        :param model: If a model is already generated it can be provided here to avoid
            having to generate the model again.
        :param before: If provided the new row will be placed right before that row
            instance.
        :param user_field_names: Whether or not the values are keyed by the internal
            Baserow field name (field_1,field_2 etc) or by the user field names.
        :param values_already_prepared: Whether or not the values are already sanitized
            and validated for every field and can be used directly by the handler
            without any further check.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :raises FieldDataConstraintException: When a field data constraint is violated.
        :return: The created row instance.
        :rtype: Model
        """

        if not values:
            values = {}

        if model is None:
            model = table.get_model()

        if user_field_names:
            values = self.map_user_field_name_dict_to_internal(
                model._field_objects, values
            )

        if not values_already_prepared:
            values_with_defaults = self.prepare_values_with_defaults(
                model._field_objects, [values]
            )
            prepared_values = self.prepare_values(
                model._field_objects, values_with_defaults[0]
            )
        else:
            prepared_values = values

        return self.force_create_rows(
            user,
            table,
            [prepared_values],
            before_row=before,
            model=model,
            send_webhook_events=send_webhook_events,
            values_already_prepared=True,
        ).created_rows[0]

    # noinspection PyMethodMayBeStatic
    def map_user_field_name_dict_to_internal(
        self,
        field_objects,
        values,
    ):
        """
        Takes the field objects for a model and a dictionary keyed by user specified
        field names for that model. Then will convert the keys from the user names to
        the internal Baserow field names which look like field_1, field_2 and
        correspond to the actual database column names.

        :param field_objects: The field objects for a model.
        :param values: A dictionary keyed by user field names to values.
        :return: A dictionary with the same values but the keys converted to the
            corresponding internal baserow field name (field_1,field_2 etc)
        """

        to_internal_name = {}
        for field_object in field_objects.values():
            to_internal_name[field_object["field"].name] = field_object["name"]

        mapped_back_to_internal_field_names = {}
        for user_field_name, value in values.items():
            internal_name = to_internal_name[user_field_name]
            mapped_back_to_internal_field_names[internal_name] = value
        values = mapped_back_to_internal_field_names
        return values

    def update_row_by_id(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        values: Dict[str, Any],
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        values_already_prepared: bool = False,
        check_linked_tables: bool = True,
    ) -> GeneratedTableModelForUpdate:
        """
        Updates one or more values of the provided row_id.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be updated.
        :param row_id: The id of the row that must be updated.
        :param values: The values that must be updated. The keys must be the field ids.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the row is updated in the view.
            This can result in different permissions checks.
        :param values_already_prepared: Whether or not the values are already sanitized
            and validated for every field and can be used directly by the handler
            without any further check.
        :param check_linked_tables: Whether writing a link requires read access to the
            linked table.
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        :return: The updated row instance.
        """

        if model is None:
            model = table.get_model()

        with transaction.atomic():
            row = self.get_row_for_update(
                user,
                table,
                row_id,
                enhance_by_fields=True,
                model=model,
                view=view,
            )
            return self.update_row(
                user,
                table,
                row,
                values,
                model=model,
                view=view,
                values_already_prepared=values_already_prepared,
                check_linked_tables=check_linked_tables,
            )

    def check_can_update_row_values(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        row_ids: Optional[List[int]] = None,
    ) -> Type[GeneratedTableModel]:
        """
        Checks that the user may write the given values in the table's rows, like
        when updating a row by hand.

        :param user: The user on whose behalf the values are written.
        :param table: The table of the rows.
        :param rows_values: The values to write, keyed by field.
        :param model: The table model, if it has already been generated.
        :param view: The view the rows are updated through, if any.
        :param row_ids: The ids of the updated rows, if known.
        :raises PermissionDenied: If the user may not write the values.
        :return: The table model.
        """

        self._check_permissions_with_view_fallback(
            UpdateDatabaseRowOperationType.type,
            UpdateViewRowOperationType.type,
            user,
            table,
            view,
            row_ids,
        )

        if model is None:
            model = table.get_model()

        self._raise_if_values_contain_hidden_fields(user, view, rows_values)
        self._check_write_fields_values_permissions(user, model, rows_values)
        return model

    def update_row(
        self,
        user: AbstractUser,
        table: Table,
        row: GeneratedTableModelForUpdate,
        values: Dict[str, Any],
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        values_already_prepared: bool = False,
        check_linked_tables: bool = True,
    ) -> GeneratedTableModelForUpdate:
        """
        Updates one or more values of the provided row_id.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be updated.
        :param row: the row that must be updated.
        :param values: The values that must be updated. The keys must be the field ids.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the row is updated in the view.
            This can result in different permissions checks.
        :param values_already_prepared: Whether or not the values are already sanitized
            and validated for every field and can be used directly by the handler
            without any further check.
        :param check_linked_tables: Whether writing a link requires read access to the
            linked table. Undo and redo restore values of the user's own action, so
            they don't need it.
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        :raises FieldDataConstraintException: When a field data constraint is violated.
        :return: The updated row instance.
        """

        model = self.check_can_update_row_values(
            user, table, [values], model=model, view=view, row_ids=[row.id]
        )
        if check_linked_tables:
            self.check_can_read_linked_tables(user, model, [values], view=view)

        if not values_already_prepared:
            values = self.prepare_values(model._field_objects, values)

        self.force_update_rows(
            user,
            table,
            [{**values, "id": row.id}],
            model=model,
            rows_to_update=cast(RowsForUpdate, [row]),
            values_already_prepared=True,
        )
        # Preserve the single-row API's in-place update contract, including refreshed
        # formula values and invalidation of any prefetched relations.
        row.refresh_from_db()
        del row._m2m_values
        return row

    def send_dependant_rows_updated(
        self,
        user: Optional[AbstractUser],
        table: Table,
        dependant_rows_updates: List[DependantRowsUpdate],
        send_realtime_update: bool = True,
    ) -> None:
        """
        Notifies receivers about rows whose values changed as a consequence of
        a change in the starting table, so realtime events can be sent.

        :param user: The user on whose behalf the change was made, if any.
        :param table: The starting table where the change originated.
        :param dependant_rows_updates: The rows per affected table whose values
            changed as a consequence of the change.
        :param send_realtime_update: Forwarded to the receivers so they can
            skip sending realtime events.
        """

        if not dependant_rows_updates:
            return
        dependant_rows_updated.send(
            self,
            user=user,
            table=table,
            dependant_rows_updates=dependant_rows_updates,
            send_realtime_update=send_realtime_update,
        )

    def cascade_dependant_rows_update(
        self,
        table: Table,
        cascade_row_ids: Iterable[int],
        cascade_field_ids: Iterable[int],
        exclude_row_ids: Iterable[int],
    ) -> List[DependantRowsUpdate]:
        """
        Rows changed by field rules only reach the acting user via the HTTP
        response, so other subscribers need them as dependant rows updates.

        :param table: The table the cascaded changes happened in.
        :param cascade_row_ids: The ids of the rows changed by field rules.
        :param cascade_field_ids: The ids of the fields whose values changed.
        :param exclude_row_ids: Row ids already broadcast by the row signals,
            to be excluded.
        :return: A single-entry list with the update for the table, or an empty
            list when no rows remain.
        """

        row_ids = sorted(set(cascade_row_ids) - set(exclude_row_ids))
        if not row_ids:
            return []
        return [
            DependantRowsUpdate(
                table=table,
                row_ids=row_ids,
                field_ids=sorted(cascade_field_ids),
                requires_refresh=False,
            )
        ]

    def update_dependencies_of_rows_updated(
        self,
        table: Table,
        updated_rows: List[GeneratedTableModel],
        model: Type[GeneratedTableModel],
        updated_field_ids: Set[int],
        m2m_change_tracker: Optional[RowM2MChangeTracker] = None,
        skip_search_updates: bool = False,
        collect_dependant_rows: bool = True,
    ) -> Tuple[List["DjangoField"], List[DependantRowsUpdate]]:
        """
        Prepares a list of fields that are dependent on the updated fields and updates
        them.

        :param table: The table where the rows are updated.
        :param updated_rows: The rows that are updated.
        :param model: The model of the table.
        :param updated_field_ids: The field ids that are updated.
        :param m2m_change_tracker: The tracker that keeps track of the many to many
            changes.
        :param skip_search_updates: Set to True to skip search updates.
        :param collect_dependant_rows: Set to False when no realtime events will
            be sent, to skip tracking the affected rows per table.
        :return: The dependant fields that are updated and the rows per table whose
            values changed as a consequence, for realtime events.
        """

        field_cache = FieldCache()
        field_cache.cache_model(model)
        all_dependent_fields_grouped_by_depth = (
            FieldDependencyHandler.group_all_dependent_fields_by_level(
                table.id,
                updated_field_ids,
                field_cache,
                associated_relations_changed=True,
                database_id_prefilter=table.database_id,
            )
        )
        deleted_m2m_rels_per_link_field = None
        if m2m_change_tracker is not None:
            deleted_m2m_rels_per_link_field = (
                m2m_change_tracker.get_deleted_link_row_rels_for_update_collector()
            )
        update_collector = FieldUpdateCollector(
            table,
            starting_row_ids=[row.id for row in updated_rows],
            deleted_m2m_rels_per_link_field=deleted_m2m_rels_per_link_field,
            collect_dependant_rows=collect_dependant_rows,
        )
        update_collector.set_dependant_fields(
            dependant_field
            for dependant_fields_group in all_dependent_fields_grouped_by_depth
            for dependant_field, _, _ in dependant_fields_group
        )
        updated_fields = []
        for depth, dependant_fields_group in enumerate(
            all_dependent_fields_grouped_by_depth
        ):
            dependency_context = DependencyContext(depth=depth)
            for (
                dependant_field,
                dependant_field_type,
                path_to_starting_table,
            ) in dependant_fields_group:
                updated_fields.append(dependant_field)
                dependant_field_type.row_of_dependency_updated(
                    dependant_field,
                    updated_rows,
                    update_collector,
                    field_cache,
                    path_to_starting_table,
                    dependency_context,
                )
            update_collector.apply_updates_and_get_updated_fields(
                field_cache, skip_search_updates
            )
        return updated_fields, update_collector.get_dependant_rows_updates()

    def force_create_rows(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        before_row: Optional[GeneratedTableModel] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        generate_error_report: bool = False,
        skip_search_update: bool = False,
        signal_params: Optional[Dict] = None,
        values_already_prepared: bool = False,
    ) -> CreatedRowsData:
        """
        Creates new rows for a given table without checking permissions. It also calls
        the rows_created signal.

        :param user: The user of whose behalf the rows are created.
        :param table: The table for which the rows should be created.
        :param rows_values: List of rows values for rows that need to be created.
        :param before_row: If provided the new rows will be placed right before the
            before_row.
        :param model: If the correct model has already been generated it can be provided
            so that it does not have to be generated for a second time.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param generate_error_report: When set to True the return
        :param skip_search_update: If you want to instead trigger the search handler
            cells update later on after many create_rows calls then set this to True
            but make sure you trigger it eventually.
        :param signal_params: Additional parameters that are added to the signal.
        :param values_already_prepared: Whether to use the supplied values directly,
            skipping defaults and value preparation.
        :return: The created row instances.

        """

        if model is None:
            model = table.get_model()

        if signal_params is None:
            signal_params = {}

        audit_user = user_for_row_audit_columns(user)

        unique_orders = self.get_unique_orders_before_row(
            before_row, model, amount=len(rows_values)
        )
        # Inserts fill the columns of trashed fields, so they can be restored with a
        # value. If the trash cleanup dropped one after the model was built, the
        # insert must use a model built without it. The local and model caches
        # can still hold the old model.
        if model.get_names_of_purged_trashed_fields():
            model = table.get_model(use_cache=False)

        report = {}
        if values_already_prepared:
            prepared_rows_values = [values.copy() for values in rows_values]
        else:
            rows_values_with_defaults = self.prepare_values_with_defaults(
                model._field_objects, rows_values
            )
            prepared_rows_values, errors = self.prepare_rows_in_bulk(
                model._field_objects,
                rows_values_with_defaults,
                generate_error_report=generate_error_report,
            )
            report.update({index: err for index, err in errors.items()})

        before_return = before_rows_create.send(
            self, user=user, table=table, model=model
        )

        field_rules_handler = FieldRuleHandler(table, user)
        field_rules_handler.on_rows_create(prepared_rows_values)

        rows_relationships = []
        for index, row in enumerate(
            prepared_rows_values, start=-len(prepared_rows_values)
        ):
            row_values, manytomany_values = self.extract_manytomany_values(row, model)
            row_values["order"] = unique_orders[index]

            if getattr(model, CREATED_BY_COLUMN_NAME, None):
                row_values[CREATED_BY_COLUMN_NAME] = audit_user

            if getattr(model, LAST_MODIFIED_BY_COLUMN_NAME, None):
                row_values[LAST_MODIFIED_BY_COLUMN_NAME] = audit_user

            instance = model(**row_values)
            field_rules_handler.validate_row(instance)

            relations = {
                field_name: value
                for field_name, value in manytomany_values.items()
                if value and len(value) > 0
            }
            rows_relationships.append((instance, relations))
            # This is a hack to make `BaserowExpressionField.pre_save` (called
            # by bulk_create immediately below) being able to access the
            # relationships values, so the formula can be correctly computed
            # when saving the row, before the many to many relationships are
            # saved.
            instance._m2m_values = relations

        cascade_updated = field_rules_handler.collector.get_processed_rows()

        rows = [row for (row, _) in rows_relationships]

        def safe_bulk_create():
            try:
                with transaction.atomic():
                    return model.objects.bulk_create(rows)
            except Exception as exc:
                if is_unique_violation_error(exc):
                    if not generate_error_report:
                        raise FieldDataConstraintException()

                    for index, (row, _) in enumerate(rows_relationships):
                        report[index] = {
                            "non_field_errors": [
                                "Row was not inserted due to conflicts or constraints"
                            ]
                        }
                    return []
                else:
                    raise exc

        try:
            inserted_rows = safe_bulk_create()
        except Exception as exc:
            if is_index_row_size_error(exc):
                from baserow.contrib.database.views.handler import (
                    ViewIndexingHandler,
                )

                ViewIndexingHandler.handle_index_row_size_error(model.baserow_table_id)
                inserted_rows = safe_bulk_create()
            else:
                raise exc

        inserted_rows_count = len(inserted_rows)
        rows_created_counter.add(inserted_rows_count)

        many_to_many = defaultdict(list)
        m2m_change_tracker = RowM2MChangeTracker()

        for index, row in enumerate(inserted_rows):
            _, manytomany_values = rows_relationships[index]
            for field_name, value in manytomany_values.items():
                m2m_objects, _ = self._prepare_m2m_field_related_objects(
                    row, field_name, value
                )
                many_to_many[field_name].extend(m2m_objects)

                field_object = model.get_field_object(field_name)
                m2m_change_tracker.track_m2m_created_for_new_row(
                    row, field_object["field"], value
                )

        for field_name, values in many_to_many.items():
            through = getattr(model, field_name).through
            through.objects.bulk_create(values)

        _, dependant_fields, dependant_rows_updates = (
            self.update_dependencies_of_rows_created(
                model,
                inserted_rows,
                collect_dependant_rows=send_realtime_update,
            )
        )

        if cascade_updated.updated_rows:
            _, cascade_dependant_rows_updates = (
                self.update_dependencies_of_rows_updated(
                    table=table,
                    model=model,
                    updated_rows=cascade_updated.updated_rows,
                    updated_field_ids=cascade_updated.field_ids,
                    skip_search_updates=skip_search_update,
                    collect_dependant_rows=send_realtime_update,
                )
            )
            dependant_rows_updates = merge_dependant_rows_updates(
                dependant_rows_updates, cascade_dependant_rows_updates
            )

        from baserow.contrib.database.views.handler import ViewHandler

        updated_fields = [o["field"] for o in model._field_objects.values()]
        updated_field_ids = [f.id for f in updated_fields]

        ViewHandler().field_value_updated(updated_fields + dependant_fields)
        if not skip_search_update:
            SearchHandler.schedule_update_search_data(
                table,
                fields=updated_fields,
                row_ids=[r.id for r in inserted_rows] + list(cascade_updated.row_ids),
            )

        if cascade_updated.row_ids:
            cascade_updated.field_ids.update(updated_field_ids)
            updated_rows = list(
                model.objects.all()
                .enhance_by_fields()
                .filter(id__in=list(cascade_updated.row_ids))
            )
            cascade_updated.updated_rows = updated_rows

        rows_to_return = inserted_rows
        rows_values_refreshed_from_db = False
        if send_realtime_update or send_webhook_events:
            # Since the update collector can automatically update fields of
            # newly created rows without refreshing their values, we pull the
            # values again here to ensure we have the most recent updates.
            rows_to_return = list(
                model.objects.all()
                .enhance_by_fields()
                .filter(id__in=[row.id for row in inserted_rows])
            )
            rows_values_refreshed_from_db = True

        # rows_to_return might be empty if all the values were invalid, so don't
        # send the signal and run callbacks on an empty list.
        if rows_to_return:
            rows_created.send(
                self,
                rows=rows_to_return,
                before=before_row,
                user=user,
                table=table,
                model=model,
                rows_values_refreshed_from_db=rows_values_refreshed_from_db,
                send_realtime_update=send_realtime_update,
                send_webhook_events=send_webhook_events,
                prepared_rows_values=prepared_rows_values,
                m2m_change_tracker=m2m_change_tracker,
                fields=updated_fields,
                dependant_fields=dependant_fields,
                before_return=before_return,
                **signal_params,
            )
            self.send_dependant_rows_updated(
                user,
                table,
                merge_dependant_rows_updates(
                    dependant_rows_updates,
                    self.cascade_dependant_rows_update(
                        table,
                        cascade_updated.row_ids,
                        cascade_updated.field_ids,
                        exclude_row_ids=[row.id for row in inserted_rows],
                    ),
                ),
                send_realtime_update=send_realtime_update,
            )

        return CreatedRowsData(
            rows_to_return, report, updated_field_ids, cascade_updated
        )

    def create_rows(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        before_row: Optional[GeneratedTableModel] = None,
        view: Optional["View"] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        generate_error_report: bool = False,
        skip_search_update: bool = False,
        signal_params: Optional[Dict] = None,
    ) -> CreatedRowsData:
        """
        Creates new rows for a given table if the user
        belongs to the related workspace. It also calls the rows_created signal.

        :param user: The user of whose behalf the rows are created.
        :param table: The table for which the rows should be created.
        :param rows_values: List of rows values for rows that need to be created.
        :param before_row: If provided the new rows will be placed right before
            the before_row.
        :param view: Optionally provide view, if the rows were created in the view.
            This can result in different permissions checks.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param generate_error_report: When set to True the return
        :param skip_search_update: If you want to instead trigger the search handler
            cells update later on after many create_rows calls then set this to True
            but make sure you trigger it eventually.
        :param signal_params: Additional parameters that are added to the signal.
        :return: The created row instances.

        """

        self._check_permissions_with_view_fallback(
            CreateRowDatabaseTableOperationType.type,
            CreateViewRowOperationType.type,
            user,
            table,
            view,
        )

        if model is None:
            model = table.get_model()

        self._raise_if_values_contain_hidden_fields(user, view, rows_values)
        self._check_write_fields_values_permissions(user, model, rows_values)
        # View default values are applied for fields not explicitly provided by the
        # user. View defaults take priority over field-level defaults.
        self._check_linked_tables_and_apply_view_defaults(
            user, model, rows_values, view
        )

        return self.force_create_rows(
            user,
            table,
            rows_values,
            before_row,
            model,
            send_realtime_update,
            send_webhook_events,
            generate_error_report,
            skip_search_update,
            signal_params=signal_params,
        )

    def update_dependencies_of_rows_created(
        self,
        model: Type[GeneratedTableModel],
        created_rows: List[GeneratedTableModel],
        collect_dependant_rows: bool = True,
    ) -> Tuple[List["DjangoField"], List["DjangoField"], List[DependantRowsUpdate]]:
        """
        Generates a list of dependant fields that need to be updated after the rows have
        been created and updates them.

        :param model: The model of the table.
        :param rows: The rows that have been created.
        :param collect_dependant_rows: Set to False when no realtime events will
            be sent, to skip tracking the affected rows per table.
        :return: The fields of the table, the dependant fields that are updated and
            the rows per table whose values changed as a consequence, for realtime
            events.
        """

        row_ids = [row.id for row in created_rows]
        table = model.baserow_table
        update_collector = FieldUpdateCollector(
            table,
            starting_row_ids=row_ids,
            collect_dependant_rows=collect_dependant_rows,
        )

        field_cache = FieldCache()
        field_cache.cache_model(model)
        field_ids = []
        fields = []
        for field_object in model._field_objects.values():
            field_type = field_object["type"]
            field = field_object["field"]
            field_ids.append(field.id)
            fields.append(field)

            field_type.after_rows_created(
                field, created_rows, update_collector, field_cache
            )
        update_collector.apply_updates_and_get_updated_fields(field_cache)

        dependant_fields = []
        all_dependent_fields_grouped_by_depth = (
            FieldDependencyHandler.group_all_dependent_fields_by_level(
                table.id,
                field_ids,
                field_cache,
                associated_relations_changed=True,
                database_id_prefilter=table.database_id,
            )
        )
        update_collector.set_dependant_fields(
            dependant_field
            for dependant_fields_group in all_dependent_fields_grouped_by_depth
            for dependant_field, _, _ in dependant_fields_group
        )

        for depth, dependant_fields_group in enumerate(
            all_dependent_fields_grouped_by_depth
        ):
            dependency_context = DependencyContext(depth=depth)
            for (
                dependant_field,
                dependant_field_type,
                path_to_starting_table,
            ) in dependant_fields_group:
                dependant_fields.append(dependant_field)

                dependant_field_type.row_of_dependency_created(
                    dependant_field,
                    created_rows,
                    update_collector,
                    field_cache,
                    path_to_starting_table,
                    dependency_context,
                )
            update_collector.apply_updates_and_get_updated_fields(field_cache)
        return fields, dependant_fields, update_collector.get_dependant_rows_updates()

    def _prepare_m2m_field_related_objects(
        self, row: GeneratedTableModel, field_name: str, value: List[Any]
    ) -> Tuple[List[Type[Model]], Tuple[str, str]]:
        """
        Prepares the many to many related objects for a given row and field name, taking
        into account whether the field is self-referencing or not.

        :param row: The row instance for which the related objects must be prepared.
        :param field_name: The name of the field for which the related objects must be
            prepared.
        :param value: The value of the field.
        :return: A list of related objects and a tuple containing a string indicating
            the column name of the row in the through table and a string indicating the
            column name of the value in the through table.
        """

        model = row._meta.model
        through = getattr(model, field_name).through
        through_fields = through._meta.get_fields()
        value_column = None
        row_column = None

        model_field = model._meta.get_field(field_name)
        is_referencing_the_same_table = model_field.model == model_field.related_model

        # Figure out which field in the many to many through table holds the row
        # value and which one contains the value.
        for field in through_fields:
            if type(field) is not ForeignKey:
                continue

            if is_referencing_the_same_table:
                # django creates 'from_tableXmodel' and 'to_tableXmodel'
                # columns for self-referencing many_to_many relations.
                row_column = field.get_attname_column()[1]
                value_column = row_column.replace("from", "to")
                break
            elif field.remote_field.model == model:
                row_column = field.get_attname_column()[1]
            else:
                value_column = field.get_attname_column()[1]

        m2m_objects = [
            through(
                **{
                    row_column: row.id,
                    value_column: v.id if hasattr(v, "id") else v,
                }
            )
            for v in value
        ]

        return m2m_objects, (row_column, value_column)

    def validate_rows(
        self,
        table: Table,
        rows: List[Dict[str, Any]],
        progress: Optional[Progress] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Validates rows by batch and generates an error report.

        :param user: The user of whose behalf the rows are created.
        :param table: The table for which the rows should be created.
        :param rows: List of rows values for rows that need to be created.
        :param progress: Give a progress instance to track the progress of the import.
        :return: The error report.
        """

        from baserow.api.exceptions import RequestBodyValidationException
        from baserow.api.utils import validate_data
        from baserow.contrib.database.api.rows.serializers import (
            get_row_serializer_class,
        )

        if not rows:
            return {}

        if progress:
            progress.increment(state=ROW_IMPORT_VALIDATION)

        model = table.get_model()
        # Use serializer to validate incoming data
        validation_serializer = get_row_serializer_class(model)
        report = {}
        for count, chunk in enumerate(grouper(BATCH_SIZE, rows)):
            row_start_index = count * BATCH_SIZE
            try:
                validate_data(validation_serializer, list(chunk), many=True)
            except RequestBodyValidationException as e:
                for index, err in enumerate(e.detail["detail"]):
                    report[row_start_index + index] = err

            if progress:
                progress.increment(len(chunk))

        return report

    def force_create_rows_by_batch(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        progress: Optional[Progress] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        signal_params: Optional[Dict] = None,
        skip_search_update: bool = True,
    ) -> Tuple[List[GeneratedTableModel], Dict[str, Dict[str, Any]]]:
        """
        Creates rows by batch and generates an error report instead of failing on first
        error.

        :param user: The user of whose behalf the rows are created.
        :param table: The table for which the rows should be created.
        :param rows_values: List of rows values for rows that need to be created.
        :param progress: Give a progress instance to track the progress of the import.
        :param model: Optional model to prevent recomputing table model.
        :param signal_params: Additional parameters that are added to the signal.
        :param skip_search_update: When True, skip search updates. The caller is
            responsible for managing search updates.
        :return: The created rows and the error report.
        """

        if not rows_values:
            return [], {}

        if progress:
            progress.increment(state=ROW_IMPORT_CREATION)

        if model is None:
            model = table.get_model()

        report = {}
        all_created_rows = []
        for count, chunk in enumerate(grouper(BATCH_SIZE, rows_values)):
            row_start_index = count * BATCH_SIZE
            (
                created_rows,
                creation_report,
                field_ids,
                cascade_update,
            ) = self.force_create_rows(
                user=user,
                table=table,
                model=model,
                rows_values=chunk,
                generate_error_report=True,
                send_realtime_update=False,
                send_webhook_events=False,
                skip_search_update=skip_search_update,
                signal_params=signal_params,
            )

            for valid_index, field_errors in creation_report.items():
                report[int(valid_index) + row_start_index] = prepare_field_errors(
                    field_errors
                )

            if progress:
                progress.increment(len(chunk))

            all_created_rows += created_rows

        return all_created_rows, report

    def force_update_rows_by_batch(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        progress: Progress,
        model: Optional[Type[GeneratedTableModel]] = None,
        signal_params: Optional[Dict] = None,
        skip_search_update: bool = True,
    ) -> Tuple[List[Dict[str, Any] | None], Dict[str, Dict[str, Any]]]:
        """
        Updates rows by batch and generates an error report instead of failing on first
        error. If bulk update fails, falls back to individual row updates.

        :param user: The user of whose behalf the rows are updated.
        :param table: The table for which the rows should be updated.
        :param rows_values: List of rows values for rows that need to be updated.
        :param progress: Give a progress instance to track the progress of the import.
        :param model: Optional model to prevent recomputing table model.
        :param signal_params: Additional parameters that are added to the signal.
        :param skip_search_update: When True, skip search updates. The caller is
            responsible for managing search updates.
        :return: The updated rows and the error report.
        """

        if not rows_values:
            return [], {}

        if signal_params is None:
            signal_params = {}

        if progress:
            progress.increment(state=ROW_IMPORT_CREATION)

        if model is None:
            model = table.get_model()

        report = {}
        all_updated_rows = []
        for count, chunk in enumerate(grouper(BATCH_SIZE, rows_values)):
            row_start_index = count * BATCH_SIZE

            try:
                with transaction.atomic():
                    result = self.force_update_rows(
                        user=user,
                        table=table,
                        model=model,
                        rows_values=chunk,
                        send_realtime_update=False,
                        send_webhook_events=False,
                        generate_error_report=True,
                        skip_search_update=skip_search_update,
                        signal_params=signal_params,
                    )
                    report.update(result.errors)
                    all_updated_rows.extend(result.updated_rows)
            except Exception as exc:
                if is_unique_violation_error(exc):
                    for index, _ in enumerate(chunk):
                        report[row_start_index + index] = {
                            "non_field_errors": [
                                "Row was not updated due to conflicts or constraints"
                            ]
                        }
                else:
                    raise exc

            if progress:
                progress.increment(len(chunk))

        return all_updated_rows, report

    @baserow_trace(tracer)
    def import_rows(
        self,
        user: AbstractUser,
        table: Table,
        data: list[list[Any]],
        configuration: FileImportConfiguration | None = None,
        validate: bool = True,
        progress: Optional[Progress] = None,
        send_realtime_update: bool = True,
    ) -> Tuple[List[GeneratedTableModel], Dict[str, Dict[str, Any]]]:
        """
        Creates new rows for a given table if the user belongs to the related
        workspace. It also calls the rows_created passing the
        send_realtime_update parameter. The data are validated before the
        creation if validate is True. when a row fails to import, it doesn't
        stop the import. Instead an error report is created with the raised
        error for each field of each failing rows.

        :param user: The user of whose behalf the rows are created.
        :param table: The table for which the rows should be created.
        :param data: List of rows values for rows that need to be created.
        :param configuration: Optional import configuration dict.
        :param validate: If True the data are validated before the import.
        :param progress: Give a progress instance to track the progress of the
            import.
        :param send_realtime_update: The parameter passed to the rows_created
            signal indicating if a realtime update should be send.
        :return: The created row instances and the error report.
        :raises FieldNotInTable: If a configured skipped field is missing, or an
            upsert field is absent from the import schema or cannot be written.
        """

        workspace = table.database.workspace
        CoreHandler().check_permissions(
            user,
            ImportRowsDatabaseTableOperationType.type,
            workspace=workspace,
            context=table,
        )

        configuration = configuration or {}

        model = table.get_model()

        error_report = RowErrorReport(data)
        upsert_field_ids = configuration.get("upsert_fields") or []
        update_handler = UpsertRowsMappingHandler(
            table=table,
            upsert_fields=upsert_field_ids,
            upsert_values=configuration.get("upsert_values") or [],
        )
        update_handler.validate()

        skipped_field_ids = configuration.get("skipped_fields", []) or []
        try:
            skipped_fields = [
                model.get_field_object_by_id(field_id)["field"]
                for field_id in skipped_field_ids
            ]
        except ValueError:
            raise FieldNotInTable("The field ID is not found in the table.")

        fields = self.get_import_fields(
            user,
            table,
            model=model,
            import_field_ids=configuration.get("import_fields"),
        )
        initially_unwritable_field_ids = {
            field.id for field in self._get_unwritable_fields(user, model, fields)
        }
        import_field_ids = {field.id for field in fields}
        if any(
            field_id not in import_field_ids
            or field_id in initially_unwritable_field_ids
            for field_id in upsert_field_ids
        ):
            raise FieldNotInTable(
                "An upsert field is missing from the import schema or not writable."
            )

        for index, row in enumerate(data):
            # Check row length
            if len(row) > len(fields):
                error_report.add_error(
                    index,
                    {"non_field_errors": ["Too many values in this line."]},
                )
            else:
                new_row = list(row)
                # Fill incomplete rows with empty values
                new_row.extend([None] * (len(fields) - len(row)))

                # Reshape data by field as expected by the import
                error_report.update_row(
                    index,
                    {
                        f"field_{fields[index].id}": value
                        for index, value in enumerate(new_row)
                        if fields[index].id not in initially_unwritable_field_ids
                    },
                )

        # Rows matched by an upsert don't write their skipped fields.
        skipped_field_names = {field.db_column for field in skipped_fields}
        update_map = update_handler.process_map
        valid_rows, original_row_index_mapping = (
            error_report.get_valid_rows_and_mapping()
        )
        self.check_can_read_linked_tables(
            user,
            model,
            [
                {k: v for k, v in row.items() if k not in skipped_field_names}
                if update_map.get(original_row_index_mapping[index])
                else row
                for index, row in enumerate(valid_rows)
            ],
        )

        # STEP 1: pre-validate data with serializer
        if validate:
            (
                valid_rows,
                original_row_index_mapping,
            ) = error_report.get_valid_rows_and_mapping()

            validation_sub_progress = (
                progress.create_child(50, len(valid_rows)) if progress else None
            )

            validation_report = self.validate_rows(
                table, valid_rows, progress=validation_sub_progress
            )

            for index, error in validation_report.items():
                error_report.add_error(original_row_index_mapping[int(index)], error)

        (
            valid_rows,
            original_row_index_mapping,
        ) = error_report.get_valid_rows_and_mapping()

        # STEP 2: create rows in DB
        creation_sub_progress = (
            progress.create_child(50 if validate else 100, len(valid_rows))
            if progress
            else None
        )

        # Make sure to exclude fields that cannot be written by the user.
        # NOTE: all rows contain the same fields, so we can just check the first one
        unwritable_fields = self._check_write_fields_values_permissions(
            user, model, valid_rows[:1], raise_if_not_permitted=False
        )
        unwritable_field_names = set(f.db_column for f in unwritable_fields)
        valid_rows = [
            {k: v for k, v in row.items() if k not in unwritable_field_names}
            for row in valid_rows
        ]

        # split rows to insert and update lists. If there's no upsert field selected,
        # this will not populate rows_values_to_update.
        rows_values_to_create = []
        rows_values_to_update = []
        if update_map:
            for current_idx, import_idx in original_row_index_mapping.items():
                row = valid_rows[current_idx]
                if update_idx := update_map.get(import_idx):
                    # For upsert operations, filter out skipped fields that were
                    # explicitly marked to be ignored during import. This ensures
                    # that existing values in those fields are preserved in the
                    # database rather than being overwritten.
                    filtered_row = {
                        k: v for k, v in row.items() if k not in skipped_field_names
                    }
                    filtered_row["id"] = update_idx
                    rows_values_to_update.append(filtered_row)
                else:
                    rows_values_to_create.append(row)
        else:
            rows_values_to_create = valid_rows

        if rows_values_to_update:
            CoreHandler().check_permissions(
                user,
                UpdateDatabaseRowOperationType.type,
                workspace=workspace,
                context=table,
            )

        changed_rows = len(rows_values_to_create) + len(rows_values_to_update)
        full_field_search_update = self._should_use_full_field_search_update_for_import(
            changed_rows, model
        )

        created_rows, creation_report = self.force_create_rows_by_batch(
            user,
            table,
            rows_values_to_create,
            progress=creation_sub_progress,
            model=model,
            skip_search_update=full_field_search_update,
        )

        if rows_values_to_update:
            updated_rows, updated_report = self.force_update_rows_by_batch(
                user,
                table,
                rows_values_to_update,
                progress=creation_sub_progress,
                model=model,
                skip_search_update=full_field_search_update,
            )

        # Add errors to global report
        for index, error in creation_report.items():
            error_report.add_error(
                original_row_index_mapping[int(index)],
                error,
            )

        if rows_values_to_update:
            for index, error in updated_report.items():
                error_report.add_error(
                    original_row_index_mapping[int(index)],
                    error,
                )

        if send_realtime_update:
            # Just send a single table_updated here as realtime update instead
            # of rows_created because we might import a lot of rows.
            table_updated.send(self, table=table, user=user, force_table_refresh=True)

        if full_field_search_update and changed_rows > 0:
            SearchHandler.schedule_update_search_data(table)

        return created_rows, error_report.to_dict()

    def get_import_fields(
        self,
        user: AbstractUser,
        table: Table,
        model: Optional[GeneratedTableModel] = None,
        import_field_ids: Optional[List[int]] = None,
    ) -> List["Field"]:
        """
        Returns the ordered fields represented by positional file-import values.

        When ``import_field_ids`` is provided, its order is authoritative and is
        preserved even if write permissions changed after the import was queued. The
        write-permission check immediately before persistence still removes values the
        user can no longer write. Without an explicit snapshot, fields the user cannot
        currently write are omitted just like structurally read-only fields.

        :param user: The user whose field write permissions should be applied when no
            explicit import schema is provided.
        :param table: The table receiving the imported rows.
        :param model: An optional generated table model to reuse.
        :param import_field_ids: An optional ordered snapshot of the field IDs
            represented by each positional row value.
        :return: The ordered fields represented by the positional import schema.
        :raises FieldNotInTable: If an explicit field ID is duplicated, missing from
            the table, or belongs to a structurally read-only field.
        """

        if model is None:
            model = table.get_model()

        fields = [
            field_object["field"]
            for field_object in model._field_objects.values()
            if not field_object["type"].read_only
            and not field_object["field"].read_only
        ]
        fields.sort(key=lambda field: (not field.primary, field.order, field.id))

        if import_field_ids is not None:
            fields_by_id = {field.id: field for field in fields}
            if len(import_field_ids) != len(set(import_field_ids)) or any(
                field_id not in fields_by_id for field_id in import_field_ids
            ):
                raise FieldNotInTable(
                    "An import field is duplicated, missing, or not writable."
                )
            return [fields_by_id[field_id] for field_id in import_field_ids]

        unwritable_fields = self._get_unwritable_fields(user, model, fields)
        unwritable_field_ids = {field.id for field in unwritable_fields}
        return [field for field in fields if field.id not in unwritable_field_ids]

    def get_fields_metadata_for_row_history(
        self,
        row: GeneratedTableModelForUpdate,
        updated_fields: List["DjangoField"],
        metadata,
    ) -> FieldsMetadata:
        """
        Serializes the metadata for the fields that have changed for a given
        row. This method is useful for row_history to be able
        to reconstruct the row fields values as they were before.
        """

        fields_metadata = metadata or {}
        for field in updated_fields:
            if hasattr(row, field.db_column):
                field_type = field_type_registry.get_by_model(field)
                field_metadata = field_type.serialize_metadata_for_row_history(
                    field, row, fields_metadata.get(f"field_{field.id}", None)
                )
                fields_metadata[f"field_{field.id}"] = field_metadata
        return {"id": row.id, **fields_metadata}

    def get_fields_metadata_for_rows(
        self,
        rows: List[GeneratedTableModelForUpdate],
        updated_fields: List["DjangoField"],
        fields_metadata_by_row_id=None,
    ) -> Dict[RowId, FieldsMetadata]:
        """
        For each row, return a dictionary containing the metadata of the
        modified fields, allowing the modified value to be
        reconstructed later.
        """

        rows_by_id = {row.id: row for row in rows}

        if fields_metadata_by_row_id is None:
            fields_metadata_by_row_id: Dict[RowId, FieldsMetadata] = {}
        else:
            fields_metadata_by_row_id = deepcopy(fields_metadata_by_row_id)

        for row_id, original_row in rows_by_id.items():
            fields_metadata = self.get_fields_metadata_for_row_history(
                original_row,
                updated_fields,
                fields_metadata_by_row_id.get(row_id, None),
            )
            fields_metadata_by_row_id[row_id] = fields_metadata

        return fields_metadata_by_row_id

    def _check_write_fields_values_permissions(
        self,
        user: AbstractUser,
        model: GeneratedTableModel,
        rows_values: List[Dict[str, Any]],
        raise_if_not_permitted: bool = True,
    ) -> List["Field"]:
        """
        Verifies if the user has permission to write the values of the fields
        provided in the rows_values. If the user does not have permission,
        a PermissionDenied exception is raised.

        :param user: The user to check permissions for.
        :param model: The model containing the fields.
        :param rows_values: The rows values to check permissions for.
        :return: If raise_if_not_permitted is False, returns the list of fields
            that the user does not have permission to write.
        :raises PermissionDenied: If the user does not have permission to write
            the values of the specified fields.
        """

        field_ids = self._extract_field_ids_from_row_values(rows_values, model)

        fields = [
            fo["field"]
            for fo in model.get_field_objects(include_trash=True)
            if fo["field"].id in field_ids
        ]
        unwritable_fields = self._get_unwritable_fields(user, model, fields)
        if unwritable_fields and raise_if_not_permitted:
            raise FieldsNotWritable(unwritable_fields)
        return unwritable_fields

    def get_linked_tables_written_by_rows_values(
        self, model: GeneratedTableModel, rows_values: List[Dict[str, Any]]
    ) -> List[Table]:
        """
        Returns the tables that the provided rows values would link rows from. A link
        row field with an empty value is ignored because clearing a relationship
        doesn't reveal anything about the linked table.

        :param model: The model of the table that the values are written to.
        :param rows_values: The rows values, keyed by field name or field id.
        :return: The distinct linked tables, with their workspace selected.
        """

        link_row_table_ids_by_field_id = {
            field_id: field_object["field"].link_row_table_id
            for field_id, field_object in model._field_objects.items()
            if hasattr(field_object["field"], "link_row_table_id")
        }
        if not link_row_table_ids_by_field_id:
            return []

        linked_table_ids = set(link_row_table_ids_by_field_id.values())
        table_ids = set()
        for row_values in rows_values:
            non_empty_values = {key: val for key, val in row_values.items() if val}
            for field_id in self.extract_field_ids_from_dict(non_empty_values):
                if field_id in link_row_table_ids_by_field_id:
                    table_ids.add(link_row_table_ids_by_field_id[field_id])
            if table_ids == linked_table_ids:
                break

        if not table_ids:
            return []

        return list(
            Table.objects.filter(id__in=table_ids).select_related("database__workspace")
        )

    def check_can_list_rows_of_tables(self, user: AbstractUser, tables: List[Table]):
        """
        Checks that the user can list the rows of all the provided tables, with one
        batch per workspace so the queries don't grow with the number of tables.

        :param user: The user to check permissions for.
        :param tables: The tables to check, with their workspace selected.
        :raises CannotReadLinkedTable: If the user can't list the rows of a table.
        """

        tables_by_workspace = defaultdict(list)
        for table in tables:
            tables_by_workspace[table.database.workspace].append(table)

        for workspace, workspace_tables in tables_by_workspace.items():
            checks = {
                table: PermissionCheck(
                    user, ListRowsDatabaseTableOperationType.type, table
                )
                for table in workspace_tables
            }
            results = CoreHandler().check_multiple_permissions(
                list(checks.values()), workspace=workspace
            )
            for table, check in checks.items():
                if results[check] is not True:
                    raise CannotReadLinkedTable(table.id, actor=user)

    def check_can_read_linked_tables(
        self,
        user: AbstractUser,
        model: GeneratedTableModel,
        rows_values: List[Dict[str, Any]],
        view: Optional["View"] = None,
    ):
        """
        Verifies that the user can read every table the rows values link rows from.
        Linking a row returns its primary field value, and matching by name reveals
        whether it exists, so writing a link is a read of the linked table.

        A link to the table itself can also be allowed by the view the row is written
        in, as long as the linked rows are visible in that view.

        :param user: The user to check permissions for.
        :param model: The model of the table that the values are written to.
        :param rows_values: The rows values to check.
        :param view: The view the row is written in, if any.
        :raises CannotReadLinkedTable: If the user can't read a linked table.
        """

        linked_tables = self.get_linked_tables_written_by_rows_values(
            model, rows_values
        )
        table_id = model.baserow_table_id
        other_tables = [
            table for table in linked_tables if view is None or table.id != table_id
        ]
        self.check_can_list_rows_of_tables(user, other_tables)
        if len(other_tables) != len(linked_tables):
            self._check_can_read_self_links_in_view(user, model, rows_values, view)

    def get_rows_values_to_check_for_linked_tables(
        self,
        model: GeneratedTableModel,
        rows_values: List[Dict[str, Any]],
        view: Optional["View"],
        view_defaults: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Returns the values of the rows created in the view whose linked tables must be
        readable. Views that authorize their defaults when they're configured don't
        need the defaults to be checked, also when they're sent as values. Other views
        need the defaults that the values don't override to be checked.

        :param model: The model of the table that the rows are created in.
        :param rows_values: The values of the rows that are created.
        :param view: The view the rows are created in, if any.
        :param view_defaults: The default values of the view.
        :return: A copy of the rows values to check.
        """

        if view is None or not view_defaults:
            return [dict(row_values) for row_values in rows_values]

        ownership_type = view_ownership_type_registry.get(view.ownership_type)
        if not ownership_type.default_values_authorized_when_configured:
            return [{**view_defaults, **row_values} for row_values in rows_values]

        return [
            {
                field_name: value
                for field_name, value in row_values.items()
                if field_name not in view_defaults
                or not self._links_same_rows(
                    model, field_name, value, view_defaults[field_name]
                )
            }
            for row_values in rows_values
        ]

    def _links_same_rows(
        self, model: GeneratedTableModel, field_name: str, value: Any, other: Any
    ) -> bool:
        """
        Returns whether both values of the link row field link the same row ids.
        Values that contain names never match, because a name can resolve to another
        row.
        """

        field_ids = self.extract_field_ids_from_keys([field_name])
        field_object = model._field_objects.get(field_ids[0]) if field_ids else None
        if field_object is None or not hasattr(
            field_object["field"], "link_row_table_id"
        ):
            return False

        def get_row_ids(link_value):
            if not isinstance(link_value, list):
                return None
            row_ids = set()
            for item in link_value:
                if isinstance(item, dict):
                    item = item.get("id")
                if not isinstance(item, int) or isinstance(item, bool):
                    return None
                row_ids.add(item)
            return row_ids

        row_ids = get_row_ids(value)
        return row_ids is not None and row_ids == get_row_ids(other)

    def _check_linked_tables_and_apply_view_defaults(
        self,
        user: AbstractUser,
        model: GeneratedTableModel,
        rows_values: List[Dict[str, Any]],
        view: Optional["View"],
    ):
        """
        Verifies that the user can read the tables that the created rows link rows
        from, and then applies the view's default values to the rows values for the
        fields they don't provide.

        :param user: The user to check permissions for.
        :param model: The model of the table that the rows are created in.
        :param rows_values: The values of the rows that are created, updated in place.
        :param view: The view the rows are created in, if any.
        :raises CannotReadLinkedTable: If the user can't read a linked table.
        """

        view_defaults = {}
        if view is not None:
            from baserow.contrib.database.views.handler import ViewHandler

            view_defaults = ViewHandler().get_view_default_values_for_row_creation(
                view, model=model
            )

        rows_values_to_check = self.get_rows_values_to_check_for_linked_tables(
            model, rows_values, view, view_defaults
        )
        self.check_can_read_linked_tables(user, model, rows_values_to_check, view=view)

        for row_values, checked_values in zip(rows_values, rows_values_to_check):
            # The check replaces self-link names by the checked ids.
            for field_name in row_values:
                if field_name in checked_values:
                    row_values[field_name] = checked_values[field_name]
            for field_name, default_value in view_defaults.items():
                row_values.setdefault(field_name, default_value)

    def _check_can_read_self_links_in_view(
        self,
        user: AbstractUser,
        model: GeneratedTableModel,
        rows_values: List[Dict[str, Any]],
        view: "View",
    ):
        """
        Verifies that the user can read the table or, if not, that all the rows the
        values link to the table itself are visible in the view. A name or id that
        doesn't match a row is refused like a row outside of the view, so the two can't
        be told apart. The names are replaced by the checked ids in the rows values.

        :param user: The user to check permissions for.
        :param model: The model of the table that the values are written to.
        :param rows_values: The rows values to check.
        :param view: The view the row is written in.
        :raises LinkedRowsNotVisibleInView: If a linked row isn't visible in the view.
        """

        table = model.baserow_table
        if CoreHandler().check_permissions(
            user,
            ListRowsDatabaseTableOperationType.type,
            workspace=table.database.workspace,
            context=table,
            raise_permission_exceptions=False,
        ):
            return

        self_link_field_objects = {
            field_id: field_object
            for field_id, field_object in model._field_objects.items()
            if getattr(field_object["field"], "link_row_table_id", None) == table.id
        }
        values_by_field_id = defaultdict(dict)
        for row_index, row_values in enumerate(rows_values):
            for key, value in row_values.items():
                field_ids = self.extract_field_ids_from_keys([key])
                if value and field_ids and field_ids[0] in self_link_field_objects:
                    values_by_field_id[field_ids[0]][row_index] = (key, value)

        row_ids = set()
        for field_id, values_by_row in values_by_field_id.items():
            field_object = self_link_field_objects[field_id]
            try:
                row_ids_by_row = field_object["type"].prepare_value_for_db_in_bulk(
                    field_object["field"],
                    {index: value for index, (_, value) in values_by_row.items()},
                )
            except ValidationError as exc:
                # Only a name without a row says something about the hidden rows.
                if getattr(exc, "code", None) != "missing_row":
                    raise
                raise LinkedRowsNotVisibleInView(table.id, actor=user) from exc
            for row_index, (key, _) in values_by_row.items():
                # Write the checked ids, so a rename can't change the linked rows.
                rows_values[row_index][key] = row_ids_by_row[row_index]
                row_ids.update(row_ids_by_row[row_index])

        if not row_ids:
            return

        if model.objects.filter(id__in=row_ids).count() != len(row_ids):
            raise LinkedRowsNotVisibleInView(table.id, actor=user)

        try:
            self._check_permissions_with_view_fallback(
                ListRowsDatabaseTableOperationType.type,
                ListViewRowsOperationType.type,
                user,
                table,
                view,
                list(row_ids),
            )
        except PermissionDenied as exc:
            raise LinkedRowsNotVisibleInView(table.id, actor=user) from exc

    def _get_unwritable_fields(
        self,
        user: AbstractUser,
        model: GeneratedTableModel,
        fields: List["Field"],
    ) -> List["Field"]:
        """Return the fields whose values the user cannot write.

        :param user: The user whose field write permissions should be checked.
        :param model: The generated table model containing the fields.
        :param fields: The fields to check.
        :return: The fields whose values the user cannot write.
        """

        permission_checks = [
            PermissionCheck(user, WriteFieldValuesOperationType.type, field)
            for field in fields
        ]
        results = CoreHandler().check_multiple_permissions(
            permission_checks, model.baserow_table.database.workspace
        )
        return [
            check.context
            for check, has_permission in results.items()
            if not has_permission
        ]

    def _raise_if_values_contain_hidden_fields(
        self,
        user: AbstractUser,
        view: Optional["View"],
        rows_values: List[Dict[str, Any]],
    ) -> None:
        """
        Prevents editors from writing to fields they can't see. Without this,
        an editor on a restricted view could modify hidden cell values by
        including them in the request body.

        :param rows_values: A list of dicts. The hidden field IDs are resolved once and
            then checked against all provided dicts.
        """

        if view is None or not rows_values:
            return
        ownership_type = view_ownership_type_registry.get(view.ownership_type)
        hidden_ids = ownership_type.get_hidden_field_ids_for_user(user, view)
        if not hidden_ids:
            return

        for row_values in rows_values:
            for key in row_values.keys():
                field_id = get_field_id_from_field_key(key)
                if field_id is not None and field_id in hidden_ids:
                    raise PermissionDenied()

    def force_update_rows(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        model: Optional[Type[GeneratedTableModel]] = None,
        rows_to_update: Optional[RowsForUpdate] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        skip_search_update: bool = False,
        generate_error_report: bool = False,
        signal_params: Optional[Dict] = None,
        values_already_prepared: bool = False,
    ) -> UpdatedRowsData:
        """
        Updates field values in batch based on provided rows with the new
        values.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be updated.
        :param rows_values: The list of rows with new values that should be set.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param rows_to_update: If the rows to update have already been generated
            it can be provided so that it does not have to be generated for a
            second time.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param skip_search_update: If you want to instead trigger the search handler
            cells update later on after many create_rows calls then set this to True
            but make sure you trigger it eventually.
        :param generate_error_report: Generate error report if set to True.
        :param signal_params: Additional parameters that are added to the signal.
        :param values_already_prepared: Whether the values are already sanitized and
            validated and can be used without preparing them again.
        :raises RowIdsNotUnique: When trying to update the same row multiple
            times.
        :raises RowDoesNotExist: When any of the rows don't exist.
        :raises FieldDataConstraintException: When a field data constraint is violated.
        :return: An UpdatedRow named tuple containing the updated rows
            instances, the original row values and the updated fields metadata.
        """

        if signal_params is None:
            signal_params = {}

        if model is None:
            model = table.get_model()

        audit_user = user_for_row_audit_columns(user)

        if values_already_prepared:
            # Row IDs are removed below, so do not mutate the caller's dictionaries.
            prepared_rows_values = [values.copy() for values in rows_values]
            report = {}
        else:
            prepared_rows_values, errors = self.prepare_rows_in_bulk(
                model._field_objects,
                rows_values,
                generate_error_report=generate_error_report,
            )
            report = {index: err for index, err in errors.items()}
        row_ids = [r["id"] for r in prepared_rows_values]

        non_unique_ids = get_non_unique_values(row_ids)
        if len(non_unique_ids) > 0:
            raise RowIdsNotUnique(non_unique_ids)

        prepared_rows_values_by_id = {}
        for prepared_row_values in prepared_rows_values:
            row_id = prepared_row_values.pop("id")
            prepared_rows_values_by_id[row_id] = prepared_row_values

        if rows_to_update is None:
            rows_to_update = self.get_rows_for_update(model, row_ids)

        if len(rows_to_update) != len(prepared_rows_values):
            db_rows_ids = [db_row.id for db_row in rows_to_update]
            raise RowDoesNotExist(sorted(list(set(row_ids) - set(db_rows_ids))))

        updated_fields = [o["field"] for o in model._field_objects.values()]
        fields_metadata_by_row_id = self.get_fields_metadata_for_rows(
            rows_to_update, updated_fields, None
        )

        updated_field_ids = set()
        field_name_to_field = dict()
        for obj in rows_to_update:
            row_values = prepared_rows_values_by_id[obj.id]
            for field_id, field_obj in model._field_objects.items():
                field_name_to_field[field_obj["name"]] = field_obj["field"]
                if field_id in row_values or field_obj["name"] in row_values:
                    updated_field_ids.add(field_id)

        original_row_values_by_id = {}
        for row in rows_to_update:
            values = self.get_internal_values_for_fields(row, updated_field_ids)
            values["id"] = row.id
            original_row_values_by_id[row.id] = values

        before_return = before_rows_update.send(
            self,
            rows=list(rows_to_update),
            user=user,
            table=table,
            model=model,
            updated_field_ids=updated_field_ids,
            updated_rows_values=prepared_rows_values_by_id,
        )

        from baserow.contrib.database.field_rules.handlers import FieldRuleHandler

        field_rules_handler = FieldRuleHandler(table, user)
        field_rules_handler.on_rows_updated(rows_to_update, prepared_rows_values_by_id)

        field_objects_to_always_update = model.get_field_objects_to_always_update()
        # Always update fields are written even when trashed, so they hold the right
        # value when restored. Skip those whose column the trash cleanup dropped
        # after the model was built, both here and in the bulk update below.
        purged_field_names = model.get_names_of_purged_trashed_fields(
            field_objects_to_always_update
        )
        purged_attnames = {
            model._meta.get_field(name).attname for name in purged_field_names
        }
        rows_relationships = []
        for obj in rows_to_update:
            # The `updated_on` field is not updated with `bulk_update`, so we manually
            # set the value here.
            obj.updated_on = model._meta.get_field("updated_on").pre_save(
                obj, add=False
            )
            # Add "always update" fields like last_modified or last modified by fields
            # to the updated fields list so that formulas referencing them will
            # be updated correctly.
            for field_object in field_objects_to_always_update:
                updated_field_ids.add(field_object["field"].id)

            prepared_values = prepared_rows_values_by_id[obj.id]
            row_values, manytomany_values = self.extract_manytomany_values(
                prepared_values, model
            )

            for name, value in row_values.items():
                setattr(obj, name, value)

            if getattr(model, LAST_MODIFIED_BY_COLUMN_NAME, None):
                setattr(obj, LAST_MODIFIED_BY_COLUMN_NAME, audit_user)

            relations = {
                field_name: value
                for field_name, value in manytomany_values.items()
                if value or isinstance(value, list)
            }
            rows_relationships.append(relations)
            # This is a hack to make `BaserowExpressionField.pre_save` (called
            # immediately below here) being able to access the relationships
            # values, so the formula can be correctly computed when saving the
            # row, before the many to many relationships are saved.
            obj._m2m_values = relations

            fields_with_pre_save = model.fields_requiring_refresh_after_update()
            deferred_fields = obj.get_deferred_fields()
            for field_name in fields_with_pre_save:
                # Setting it would make it no longer deferred, so a later refresh
                # would select the dropped column.
                if field_name in purged_attnames:
                    continue
                model_field = model._meta.get_field(field_name)
                # A deferred formula belongs to a trashed field. Its `pre_save` would
                # only load the value to set it back, costing a query per row.
                if field_name in deferred_fields and isinstance(
                    model_field, BaserowExpressionField
                ):
                    continue
                setattr(
                    obj,
                    field_name,
                    model_field.pre_save(obj, add=False),
                )

            field_rules_handler.validate_row(obj)

        m2m_values_to_add = defaultdict(list)
        m2m_values_to_delete = {}
        row_column_names: Dict[str, str] = {}
        row_ids_change_m2m_per_field = defaultdict(set)

        # This update can remove link row connections with other rows. We need to keep
        # track of these so we can later update any dependant cells in those rows that
        # we used to link to. This is a dictionary where the key is the id link row
        # field in this table, and the value is a set of row ids that these rows used to
        # link to via that link row field.
        m2m_change_tracker = RowM2MChangeTracker()

        for index, row in enumerate(rows_to_update):
            manytomany_values = rows_relationships[index]
            for field_name, value in manytomany_values.items():
                row_ids_change_m2m_per_field[field_name].add(row.id)

                # If this m2m field is a link row we need to find out all connections
                # which will be removed by this update. This is so we can update
                # rows which previously were connected to an updated row, but no
                # longer are.
                field_obj = field_name_to_field[field_name]
                # Prepared values can contain model instances. Track and compare IDs.
                value_ids = [v.id if hasattr(v, "id") else v for v in value]
                m2m_change_tracker.track_m2m_update_for_field_and_row(
                    field_obj, field_name, row, value_ids
                )

                original_set_of_values = set(
                    original_row_values_by_id[row.id].get(field_name) or []
                )
                new_set_of_values = set(value_ids)
                to_add = new_set_of_values - original_set_of_values
                to_delete = original_set_of_values - new_set_of_values

                (
                    m2m_to_add,
                    (
                        row_column_name,
                        value_column,
                    ),
                ) = self._prepare_m2m_field_related_objects(
                    row, field_name, list(filter(lambda v: v in to_add, value_ids))
                )
                row_column_names[field_name] = row_column_name

                if len(to_add) > 0:
                    m2m_values_to_add[field_name].extend(m2m_to_add)

                if len(to_delete) > 0:
                    prev_q = m2m_values_to_delete.get(field_name, Q())
                    q_kwargs = {row_column_name: row.id}
                    # Delete all the row relations only if the new value is empty
                    if value_ids:
                        q_kwargs[f"{value_column}__in"] = to_delete
                    m2m_values_to_delete[field_name] = prev_q | Q(**q_kwargs)

        # The many to many relations need to be updated first because they need to
        # exist when the rows are updated in bulk. Otherwise, the formula and lookup
        # fields can't see the relations.
        for field_name, q_filters in m2m_values_to_delete.items():
            through = getattr(model, field_name).through
            delete_qs = through.objects.all().filter(q_filters)
            delete_qs._raw_delete(using=router.db_for_write(delete_qs.model))

        for field_name, m2m_to_add in m2m_values_to_add.items():
            through = getattr(model, field_name).through
            row_column_name = row_column_names[field_name]
            # Related managers hide trashed rows even though their through rows
            # still exist. Match Django's set() when inserting those links again.
            through.objects.bulk_create(m2m_to_add, ignore_conflicts=True)

        bulk_update_fields = ["updated_on"]
        if field_rules_handler.has_field_rules():
            bulk_update_fields.append(FieldRuleHandler.STATE_COLUMN_NAME)
        updated_field_ids.update(
            field_rules_handler.collector.starting_rows_updated_field_ids
        )

        # Add always update fields to update also fields that are trashed
        for field_object in field_objects_to_always_update:
            if field_object["name"] not in purged_field_names:
                bulk_update_fields.append(field_object["name"])

        if getattr(model, LAST_MODIFIED_BY_COLUMN_NAME, None):
            bulk_update_fields.append(LAST_MODIFIED_BY_COLUMN_NAME)

        for field_obj in model._field_objects.values():
            field_id = field_obj["field"].id
            field_name = field_obj["name"]
            field_type = field_obj["type"]
            model_field = model._meta.get_field(field_name)
            if (
                not isinstance(model_field, ManyToManyField)
                and field_id in updated_field_ids
                and field_type.valid_for_bulk_update(field_obj["field"])
            ):
                bulk_update_fields.append(field_name)

        if len(bulk_update_fields) > 0:

            def safe_bulk_update():
                try:
                    with transaction.atomic():
                        model.objects.bulk_update(
                            rows_to_update, bulk_update_fields, batch_size=2000
                        )
                except Exception as exc:
                    if is_unique_violation_error(exc):
                        if generate_error_report:
                            for idx, row in enumerate(rows_to_update):
                                report[idx] = {
                                    "non_field_errors": [
                                        "Row was not updated due to conflicts or constraints"
                                    ]
                                }
                            return UpdatedRowsData(
                                [],
                                [],
                                original_row_values_by_id,
                                fields_metadata_by_row_id,
                                report,
                                [],
                            )
                        raise FieldDataConstraintException()
                    else:
                        raise exc

            try:
                safe_bulk_update()
            except Exception as exc:
                if is_index_row_size_error(exc):
                    from baserow.contrib.database.views.handler import (
                        ViewIndexingHandler,
                    )

                    ViewIndexingHandler.handle_index_row_size_error(
                        model.baserow_table_id
                    )
                    safe_bulk_update()
                else:
                    raise exc

            rows_updated_counter.add(len(rows_to_update))

        cascade_updated = field_rules_handler.collector.get_processed_rows()

        cascade_fields = [
            f.db_column for f in model.get_fields() if f.id in cascade_updated.field_ids
        ]

        if cascade_updated.updated_rows:
            model.objects.bulk_update(cascade_updated.updated_rows, cascade_fields)

        dependant_fields, dependant_rows_updates = (
            self.update_dependencies_of_rows_updated(
                table,
                list(rows_to_update) + cascade_updated.updated_rows,
                model,
                updated_field_ids.union(cascade_updated.field_ids),
                m2m_change_tracker,
                collect_dependant_rows=send_realtime_update,
            )
        )

        # The cascade also changed fields on the updated rows themselves (e.g. a
        # self-link display), so report them alongside the directly edited fields.
        updated_field_ids.update(
            field.id for field in dependant_fields if field.table_id == table.id
        )

        from baserow.contrib.database.views.handler import ViewHandler

        ViewHandler().field_value_updated(updated_fields + dependant_fields)
        if not skip_search_update:
            SearchHandler.schedule_update_search_data(
                table,
                fields=[f for f in updated_fields if f.id in updated_field_ids],
                row_ids=row_ids + list(cascade_updated.row_ids),
            )

        # Reload rows from the database to get the updated values for formulas
        updated_rows_to_return = []
        cascade_updated_rows = []

        for row in (
            model.objects.all()
            .enhance_by_fields()
            .filter(id__in=list(set(chain(row_ids, cascade_updated.row_ids))))
        ):
            if row.id in row_ids:
                updated_rows_to_return.append(row)
            if row.id in cascade_updated.row_ids:
                cascade_updated_rows.append(row)

        if cascade_updated.updated_rows:
            cascade_updated.field_ids.update(updated_field_ids)

            # replace updated rows with fresh versions with formula values
            cascade_updated.updated_rows = cascade_updated_rows

        # rows_before_update is serialized in full so the frontend can
        # reconstruct the pre-update state for filter/sort/search transitions.
        # rows can be partial because the frontend merges it onto the existing row.
        rows_updated.send(
            self,
            rows=updated_rows_to_return,
            user=user,
            table=table,
            model=model,
            before_return=before_return,
            updated_field_ids=updated_field_ids,
            serialize_only_updated_fields=True,
            m2m_change_tracker=m2m_change_tracker,
            send_realtime_update=send_realtime_update,
            send_webhook_events=send_webhook_events,
            fields=[f for f in updated_fields if f.id in updated_field_ids],
            dependant_fields=dependant_fields,
            cascade_update=cascade_updated,
            **signal_params,
        )
        self.send_dependant_rows_updated(
            user,
            table,
            merge_dependant_rows_updates(
                dependant_rows_updates,
                self.cascade_dependant_rows_update(
                    table,
                    cascade_updated.row_ids,
                    cascade_updated.field_ids,
                    exclude_row_ids=row_ids,
                ),
            ),
            send_realtime_update=send_realtime_update,
        )

        fields_metadata_by_row_id = self.get_fields_metadata_for_rows(
            updated_rows_to_return, updated_fields, fields_metadata_by_row_id
        )

        updated_rows_values = [
            {
                "id": updated_row.id,
                **self.get_internal_values_for_fields(updated_row, updated_field_ids),
            }
            # split updated rows from cascade update rows
            for updated_row in updated_rows_to_return
            if updated_row.id in row_ids
        ]
        updated_rows = UpdatedRowsData(
            updated_rows_to_return,
            updated_rows_values,
            original_row_values_by_id,
            fields_metadata_by_row_id,
            report,
            updated_field_ids.union(cascade_updated.field_ids),
            cascade_update=cascade_updated,
        )

        return updated_rows

    def update_rows(
        self,
        user: AbstractUser,
        table: Table,
        rows_values: List[Dict[str, Any]],
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        rows_to_update: Optional[RowsForUpdate] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        skip_search_update: bool = False,
        generate_error_report: bool = False,
        signal_params: Optional[Dict] = None,
        check_linked_tables: bool = True,
    ) -> UpdatedRowsData:
        """
        Updates field values in batch based on provided rows with the new
        values.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be updated.
        :param rows_values: The list of rows with new values that should be set.
        :param model: If the correct model has already been generated it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the rows were updated in the view.
            This can result in different permissions checks.
        :param rows_to_update: If the rows to update have already been generated
            it can be provided so that it does not have to be generated for a
            second time.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param check_linked_tables: Whether writing a link requires read access to the
            linked table. Undo and redo restore values of the user's own action, so
            they don't need it.
        :param skip_search_update: If you want to instead trigger the search handler
            cells update later on after many create_rows calls then set this to True
            but make sure you trigger it eventually.'
        :param generate_error_report: @TODO
        :param signal_params: Additional parameters that are added to the signal.
        :raises RowIdsNotUnique: When trying to update the same row multiple
            times.
        :raises RowDoesNotExist: When any of the rows don't exist.
        :return: An UpdatedRow named tuple containing the updated rows
            instances, the original row values and the updated fields metadata.
        """

        self._check_permissions_with_view_fallback(
            UpdateDatabaseRowOperationType.type,
            UpdateViewRowOperationType.type,
            user,
            table,
            view,
            [row["id"] for row in rows_values],
        )

        if model is None:
            model = table.get_model()

        self._raise_if_values_contain_hidden_fields(user, view, rows_values)
        self._check_write_fields_values_permissions(user, model, rows_values)
        if check_linked_tables:
            self.check_can_read_linked_tables(user, model, rows_values, view=view)

        return self.force_update_rows(
            user,
            table,
            rows_values,
            model,
            rows_to_update,
            send_realtime_update,
            send_webhook_events,
            skip_search_update,
            generate_error_report=generate_error_report,
            signal_params=signal_params,
        )

    def _extract_field_ids_from_row_values(
        self, rows_values: List[Dict[str, Any]], model: GeneratedTableModel
    ) -> Set[int]:
        """
        Extracts the field ids that are updated based on the provided rows
        values. This is used to determine which fields need to be updated
        and verified for permissions.

        :param rows_values: The list of rows values to check.
        :param model: The model that should be used to get the field ids.
        :return: A set of field ids that are updated.
        """

        model_field_ids = set([field_id for field_id in model._field_objects.keys()])

        updated_field_ids = set()
        for row in rows_values:
            row_keys = self.extract_field_ids_from_dict(row)
            row_field_ids = set(row_keys) & model_field_ids
            updated_field_ids |= row_field_ids

        return updated_field_ids

    def get_rows(
        self, model: GeneratedTableModel, row_ids: List[int]
    ) -> QuerySet[GeneratedTableModel]:
        """
        Returns a list of rows based on the provided row ids.

        :param model: The model that should be used to get the rows.
        :param row_ids: The list of row ids that should be fetched.
        :return: A queryset of the fetched rows.
        """

        return model.objects.filter(id__in=row_ids).enhance_by_fields()

    def get_rows_for_update(
        self,
        model: GeneratedTableModel,
        row_ids: List[int],
    ) -> RowsForUpdate:
        """
        Get the rows to update. This method doesn't guarantee that the rows
        exist or are returned in the same order as the row_ids (as the default
        table ordering is by [order, id]).
        """

        return cast(
            RowsForUpdate, self.get_rows(model, row_ids).select_for_update(of=("self",))
        )

    def move_row_by_id(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        before_row: Optional[GeneratedTableModel] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
    ) -> GeneratedTableModelForUpdate:
        """
        Updates the row order value.

        :param user: The user of whose behalf the row is moved
        :param table: The table that contains the row that needs to be moved.
        :param row_id: The row id that needs to be moved.
        :param before_row: If provided the new row will be placed right before that row
            instance. Otherwise the row will be moved to the end.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the row is moved in the view.
            This can result in different permissions checks.
        """

        if model is None:
            model = table.get_model()

        with transaction.atomic():
            row = self.get_row_for_update(user, table, row_id, model=model, view=view)
            return self.move_row(
                user, table, row, before_row=before_row, model=model, view=view
            )

    def move_row(
        self,
        user: AbstractUser,
        table: Table,
        row: GeneratedTableModelForUpdate,
        before_row: Optional[GeneratedTableModel] = None,
        model: Optional[Type[GeneratedTableModel]] = None,
        send_webhook_events: bool = True,
        view: Optional["View"] = None,
    ) -> GeneratedTableModelForUpdate:
        """
        Updates the row order value.

        :param user: The user of whose behalf the row is moved
        :param table: The table that contains the row that needs to be moved.
        :param row: The row that needs to be moved.
        :param before_row: If provided the new row will be placed right before that row
            instance. Otherwise the row will be moved to the end.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param view: Optionally provide view, if the row is moved in the view.
            This can result in different permissions checks.
        """

        self._check_permissions_with_view_fallback(
            MoveRowDatabaseRowOperationType.type,
            MoveViewRowOperationType.type,
            user,
            table,
            view,
            [row.id],
        )

        if model is None:
            model = table.get_model()

        before_return = before_rows_update.send(
            self, rows=[row], user=user, table=table, model=model, updated_field_ids=[]
        )

        row.order = self.get_unique_orders_before_row(before_row, model)[0]
        row.save(update_fields=["order"])

        # All fields must be marked as updated because the lookup fields can depend
        # on the row order. Only fields that are specifically marked as
        # `not include_in_row_move_updated_fields` are excluded. This is for example
        # the case with the formula because that value can depend on other values and
        # must be updated in the right grouped order in
        # `update_dependencies_of_rows_updated`.
        updated_field_ids = []
        updated_fields = []
        for field_id, field_object in model._field_objects.items():
            if field_object["type"].include_in_row_move_updated_fields:
                updated_field_ids.append(field_id)
                field = field_object["field"]
                updated_fields.append(field)

        dependant_fields, dependant_rows_updates = (
            self.update_dependencies_of_rows_updated(
                table, [row], model, updated_field_ids
            )
        )

        from baserow.contrib.database.views.handler import ViewHandler

        ViewHandler().field_value_updated(updated_fields + dependant_fields)

        rows_updated.send(
            self,
            rows=[row],
            user=user,
            table=table,
            model=model,
            before_return=before_return,
            updated_field_ids=[],
            prepared_rows_values=None,
            send_webhook_events=send_webhook_events,
            fields=[],
            dependant_fields=dependant_fields,
        )
        self.send_dependant_rows_updated(user, table, dependant_rows_updates)

        return row

    def delete_row_by_id(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
    ) -> GeneratedTableModel:
        """
        Deletes an existing row of the given table and with row_id.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be deleted.
        :param row_id: The id of the row that must be deleted.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_deleted or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :returns GeneratedTableModel: removed row
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        """

        if model is None:
            model = table.get_model()

        with transaction.atomic():
            row = self.get_row(user, table, row_id, model=model, view=view)
            self.delete_row(
                user,
                table,
                row,
                model=model,
                view=view,
                send_realtime_update=send_realtime_update,
                send_webhook_events=send_webhook_events,
            )
        return row

    def delete_row(
        self,
        user: AbstractUser,
        table: Table,
        row: GeneratedTableModelForUpdate,
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
    ) -> GeneratedTableModelForUpdate:
        """
        Deletes an existing row of the given table and with row_id.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be deleted.
        :param row: The row that must be deleted.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the rows is deleted in the view.
            This can result in different permissions checks.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_deleted or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :returns GeneratedTableModelForUpdate: removed row
        """

        self._check_permissions_with_view_fallback(
            DeleteDatabaseRowOperationType.type,
            DeleteViewRowOperationType.type,
            user,
            table,
            view,
            [row.id],
        )

        if model is None:
            model = table.get_model()

        before_return = before_rows_delete.send(
            self, rows=[row], user=user, table=table, model=model
        )

        workspace = table.database.workspace
        TrashHandler.trash(
            user_for_row_audit_columns(user), workspace, table.database, row
        )
        rows_deleted_counter.add(1)

        (
            updated_fields,
            dependant_fields,
            dependant_rows_updates,
        ) = self.update_dependencies_of_rows_deleted(
            table, row, model, collect_dependant_rows=send_realtime_update
        )

        from baserow.contrib.database.views.handler import ViewHandler

        ViewHandler().field_value_updated(updated_fields + dependant_fields)

        rows_deleted.send(
            self,
            rows=[row],
            user=user,
            table=table,
            model=model,
            before_return=before_return,
            send_realtime_update=send_realtime_update,
            send_webhook_events=send_webhook_events,
            fields=updated_fields,
            dependant_fields=dependant_fields,
        )
        self.send_dependant_rows_updated(
            user, table, dependant_rows_updates, send_realtime_update
        )
        return row

    def update_dependencies_of_rows_deleted(
        self,
        table: Table,
        row: GeneratedTableModel,
        model: Type[GeneratedTableModel],
        collect_dependant_rows: bool = True,
    ) -> Tuple[List["DjangoField"], List["DjangoField"], List[DependantRowsUpdate]]:
        update_collector = FieldUpdateCollector(
            table,
            starting_row_ids=[row.id],
            collect_dependant_rows=collect_dependant_rows,
        )
        field_cache = FieldCache()
        field_cache.cache_model(model)
        updated_field_ids = []
        updated_fields = []

        for field_id, field_object in model._field_objects.items():
            updated_field_ids.append(field_id)
            field = field_object["field"]
            updated_fields.append(field)

        dependant_fields = []

        # Get dependent fields grouped by their dependency level to ensure
        # correct update order
        all_dependent_fields_grouped_by_level = (
            FieldDependencyHandler.group_all_dependent_fields_by_level(
                table.id,
                updated_field_ids,
                field_cache,
                associated_relations_changed=True,
                database_id_prefilter=table.database_id,
            )
        )
        update_collector.set_dependant_fields(
            dependant_field
            for dependent_fields_level in all_dependent_fields_grouped_by_level
            for dependant_field, _, _ in dependent_fields_level
        )

        for depth, dependent_fields_level in enumerate(
            all_dependent_fields_grouped_by_level
        ):
            dependency_context = DependencyContext(depth=depth)
            for (
                dependant_field,
                dependant_field_type,
                path_to_starting_table,
            ) in dependent_fields_level:
                dependant_fields.append(dependant_field)

                dependant_field_type.row_of_dependency_deleted(
                    dependant_field,
                    row,
                    update_collector,
                    field_cache,
                    path_to_starting_table,
                    dependency_context,
                )

            update_collector.apply_updates_and_get_updated_fields(field_cache)
        return (
            updated_fields,
            dependant_fields,
            update_collector.get_dependant_rows_updates(),
        )

    def delete_rows(
        self,
        user: AbstractUser,
        table: Table,
        row_ids: List[int],
        model: Optional[Type[GeneratedTableModel]] = None,
        view: Optional["View"] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        permanently_delete: bool = False,
        signal_params: Optional[Dict] = None,
    ) -> TrashedRows:
        """
        Trashes existing rows of the given table based on row_ids.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be deleted.
        :param row_ids: The ids of the rows that must be deleted.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
        :param view: Optionally provide view, if the rows are deleted in the view.
            This can result in different permissions checks.
        :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param permanently_delete: If `true` the rows will be permanently deleted
            instead of trashed.
        :param signal_params: Additional parameters that are added to the signal.
        """

        self._check_permissions_with_view_fallback(
            DeleteDatabaseRowOperationType.type,
            DeleteViewRowOperationType.type,
            user,
            table,
            view,
            row_ids,
        )
        return self.force_delete_rows(
            user,
            table,
            row_ids,
            model=model,
            send_realtime_update=send_realtime_update,
            send_webhook_events=send_webhook_events,
            permanently_delete=permanently_delete,
            signal_params=signal_params,
        )

    def force_delete_rows(
        self,
        user: AbstractUser,
        table: Table,
        row_ids: List[int],
        model: Optional[Type[GeneratedTableModel]] = None,
        send_realtime_update: bool = True,
        send_webhook_events: bool = True,
        permanently_delete: bool = False,
        signal_params: Optional[Dict] = None,
    ) -> TrashedRows:
        """
        Trashes existing rows of the given table based on row_ids, without checking
        user permissions.

        :param user: The user of whose behalf the change is made.
        :param table: The table for which the row must be deleted.
        :param row_ids: The ids of the rows that must be deleted.
        :param model: If the correct model has already been generated, it can be
            provided so that it does not have to be generated for a second time.
         :param send_realtime_update: If set to false then it is up to the caller to
            send the rows_created or similar signal. Defaults to True.
        :param send_webhook_events: If set the false then the webhooks will not be
            triggered. Defaults to true.
        :param permanently_delete: If `true` the rows will be permanently deleted
            instead of trashed.
        :param signal_params: Additional parameters that are added to the signal.
        :raises RowDoesNotExist: When the row with the provided id does not exist.
        """

        if signal_params is None:
            signal_params = {}

        workspace = table.database.workspace
        if model is None:
            model = table.get_model()

        non_unique_ids = get_non_unique_values(row_ids)
        if len(non_unique_ids) > 0:
            raise RowIdsNotUnique(non_unique_ids)

        rows = list(model.objects.filter(id__in=row_ids).enhance_by_fields())

        if len(row_ids) != len(rows):
            db_rows_ids = [db_row.id for db_row in rows]
            raise RowDoesNotExist(sorted(list(set(row_ids) - set(db_rows_ids))))

        before_return = before_rows_delete.send(
            self, rows=rows, user=user, table=table, model=model
        )

        if permanently_delete:
            trashed_rows = TrashedRows(row_ids=row_ids, table=table, table_id=table.id)
            # It's a bit of hack, but because the `trashed_rows` is never actually
            # created, it also doesn't have to be deleted in the
            # `permanently_delete_item` method.
            trashed_rows.delete = lambda *a, **k: None
            trash_item_type = trash_item_type_registry.get_by_model(trashed_rows)
            trash_item_type.permanently_delete_item(trashed_rows)
        else:
            trashed_rows = TrashedRows.objects.create(row_ids=row_ids, table=table)
            # It's a bit on a hack, but we're storing the fetched row objects on the
            # trashed_rows object, so that they can optionally be used later. This is
            # for example used when storing the names in the trash.
            trashed_rows.rows = rows

            TrashHandler.trash(
                user_for_row_audit_columns(user),
                workspace,
                table.database,
                trashed_rows,
            )

        rows_deleted_counter.add(len(row_ids))

        updated_field_ids = []
        updated_fields = []
        for field_id, field_object in model._field_objects.items():
            updated_field_ids.append(field_id)
            field = field_object["field"]
            updated_fields.append(field)

        update_collector = FieldUpdateCollector(
            table,
            starting_row_ids=row_ids,
            collect_dependant_rows=send_realtime_update,
        )
        field_cache = FieldCache()
        field_cache.cache_model(model)
        dependant_fields = []

        all_dependent_fields_grouped_by_level = (
            FieldDependencyHandler.group_all_dependent_fields_by_level_from_fields(
                updated_fields,
                field_cache,
                associated_relations_changed=True,
                database_id_prefilter=table.database_id,
            )
        )
        update_collector.set_dependant_fields(
            dependant_field
            for dependent_fields_level in all_dependent_fields_grouped_by_level
            for _, dependant_field, _ in dependent_fields_level
        )

        for depth, dependent_fields_level in enumerate(
            all_dependent_fields_grouped_by_level
        ):
            dependency_context = DependencyContext(depth=depth)
            for (
                table_id,
                dependant_field,
                path_to_starting_table,
            ) in dependent_fields_level:
                dependant_fields.append(dependant_field)
                dependant_field_type = field_type_registry.get_by_model(dependant_field)
                dependant_field_type.row_of_dependency_deleted(
                    dependant_field,
                    rows,
                    update_collector,
                    field_cache,
                    path_to_starting_table,
                    dependency_context,
                )
            update_collector.apply_updates_and_get_updated_fields(field_cache)

        from baserow.contrib.database.views.handler import ViewHandler

        ViewHandler().field_value_updated(updated_fields + dependant_fields)

        rows_deleted.send(
            self,
            rows=rows,
            user=user,
            table=table,
            model=model,
            before_return=before_return,
            send_realtime_update=send_realtime_update,
            send_webhook_events=send_webhook_events,
            fields=updated_fields,
            dependant_fields=dependant_fields,
            **signal_params,
        )
        self.send_dependant_rows_updated(
            user,
            table,
            update_collector.get_dependant_rows_updates(),
            send_realtime_update,
        )

        return trashed_rows

    def restore_row(
        self,
        user: AbstractUser,
        table: Table,
        row_id: int,
        view: Optional["View"] = None,
    ) -> Any:
        """
        Restores a single trashed row with optional view-level permission
        fallback. When a view is provided and the user lacks table-level
        restore permission, the view-level permission is checked as fallback.

        :param user: The user performing the restore.
        :param table: The table the row belongs to.
        :param row_id: The id of the trashed row to restore.
        :param view: Optionally provide view for permission fallback.
        :return: The restored row.
        """

        self._check_permissions_with_view_fallback(
            RestoreDatabaseRowOperationType.type,
            RestoreViewRowOperationType.type,
            user,
            table,
            view,
            [row_id],
        )
        return TrashHandler.force_restore_item(
            user, "row", row_id, parent_trash_item_id=table.id
        )

    def restore_rows(
        self,
        user: AbstractUser,
        table: Table,
        trashed_rows_entry_id: int,
        view: Optional["View"] = None,
        row_ids: Optional[List[int]] = None,
    ) -> Any:
        """
        Restores trashed rows with optional view-level permission fallback.

        :param user: The user performing the restore.
        :param table: The table the rows belong to.
        :param trashed_rows_entry_id: The id of the TrashedRows entry.
        :param view: Optionally provide view for permission fallback.
        :param row_ids: Optionally the row ids being restored, used for
            row-level permission enforcement on restricted views.
        :return: The restored trashed rows object.
        """

        self._check_permissions_with_view_fallback(
            RestoreDatabaseRowOperationType.type,
            RestoreViewRowOperationType.type,
            user,
            table,
            view,
            row_ids,
        )
        return TrashHandler.force_restore_item(
            user, "rows", trashed_rows_entry_id, parent_trash_item_id=table.id
        )

    @baserow_trace(tracer)
    def recalculate_row_orders(self, table: Table, model: GeneratedTableModel = None):
        """
        Recalculates the order to whole numbers of all rows based on the existing
        position for the provided table.

        id     old_order    new_order
        1      1.5000       2.0000
        2      1.7500       3.0000
        3      0.7500       1.0000

        :param table: The table object for which the rows orders must be recalculated.
        :param model: The already generated model if any.
        """

        if model is None:
            model = table.get_model()

        recalculate_full_orders(model)

        row_orders_recalculated.send(
            self,
            table=table,
        )


def merge_values_expression(
    row: list[str | int | float | None],
    field_handlers: "list[UpsertFieldHandler]",
    query_params: list,
) -> sql.Composable:
    """
    Create a sql expression that will produce text value from a list of row values. Any
    value, that should be interpolated, will be added to provided `query_params` list.

    :param row: a list of values in a row
    :param field_handlers: a list of field types for a row. The number of handlers
            should equal the number of values in a row.
    :param query_params: param values container
    :return:
    """

    fields = []

    for val, field_handler in zip(row, field_handlers):
        fields.append(field_handler.get_field_concat_expression())
        query_params.append(field_handler.prepare_value(val))

    return UpsertRowsMappingHandler.SEPARATOR.join(fields)


class UpsertFieldHandler:
    """
    Helper class to handle field's upsert handling.
    """

    def __init__(self, table: Table, field_id: id):
        self.table = table
        # TODO: here we are using field id, but it may be so the field_id
        #  is `'id'` string.
        try:
            self._field_def = field_def = next(
                (
                    f
                    for f in table.get_model().get_field_objects()
                    if f["field"].id == field_id
                )
            )
        except StopIteration:
            raise FieldNotInTable(field_id)

        self.field: Field = field_def["field"]
        self.field_type: FieldType = field_def["type"]
        if not self.field_type.can_upsert:
            raise IncompatibleField(self.field.id)
        self.field_name = self.field.db_column

    def prepare_value(self, value: str) -> Any:
        return self.field_type.prepare_value_for_db(self.field, value)

    def get_field_concat_expression(self) -> sql.Composable:
        column_type = sql.SQL(self.get_column_type() or "text")
        return sql.SQL(" COALESCE(CAST({}::{} AS TEXT), '<NULL>')::TEXT ").format(
            sql.Placeholder(), column_type
        )

    def get_column_type(self) -> str | None:
        table_field: DjangoField = self.field_type.get_model_field(self.field)
        return table_field.db_type(db.connection)


class UpsertRowsMappingHandler:
    """
    Helper class for mapping new rows values to existing table rows during an upsert
    operation.

    This class processes upsert values from the provided data and matches them with
    existing row IDs in the database. The resulting mapping helps determine which
    imported rows should update existing ones.

    ### Usage:

    >>> importrows = ImportRowsMappingHandler(table, [1234], [['a'], ['b']])

    # Returns a dictionary where:
    # - Keys represent the index of the upsert values in the imported dataset.
    # - Values represent the corresponding row ID in the database.
    >>> importrows.process_map
    {0: 1, 1: 2}

    # In this example:
    # - The first imported value ['a'] (index 0) corresponds to the row with ID 1.
    # - The second imported value ['b'] (index 1) corresponds to the row with ID 2.
    """

    SEPARATOR = sql.SQL(" || '__-__' || ")
    PER_CHUNK = 100

    def __init__(
        self, table: Table, upsert_fields: list[int], upsert_values: list[list[Any]]
    ):
        self.table = table
        self.table_name = table.get_database_table_name()
        self.import_fields = [UpsertFieldHandler(table, fidx) for fidx in upsert_fields]
        self.upsert_values = upsert_values

    def validate(self):
        """
        Validates if upsert configuration conforms formal requirements
        :raises InvalidRowLength:
        """

        expected_length = len(self.import_fields)
        for ridx, uval in enumerate(self.upsert_values):
            if len(uval) != expected_length:
                raise InvalidRowLength(ridx)

    @cached_property
    def process_map(self) -> dict[int, int]:
        """
        Calculates a map between import row indexes and table row ids.
        """

        # no upsert value fields, no need for mapping
        if not self.import_fields:
            return {}

        script_template = sql.SQL(
            """
        CREATE TEMP TABLE table_upsert_indexes (id INT, upsert_value TEXT, group_index INT);

        CREATE TEMP TABLE table_import (id INT, upsert_value TEXT);

        CREATE TEMP VIEW table_import_indexes AS
                SELECT id, upsert_value, RANK()
                        OVER (PARTITION BY upsert_value ORDER BY id, upsert_value )
                        AS group_index
                FROM table_import ORDER BY id ;
        """
        )

        self.execute(script_template)
        self.insert_table_values()
        self.insert_imported_values()
        # this is just a list of pairs, not very usable.
        calculated = self.calculate_map()

        # map import row idx -> update row_id in table
        return {r[1]: r[0] for r in calculated}

    @cached_property
    def connection(self):
        return db.connection

    @cached_property
    def cursor(self):
        return self.connection.cursor()

    def execute(self, query, *args, **kwargs) -> "CursorWrapper":
        self.cursor.execute(query, *args, **kwargs)
        return self.cursor

    def insert_table_values(self):
        """
        Populates temp upsert comparison table with values from an exsisting table.
        Values from multiple source columns will be normalized to one text value.
        """

        columns = self.SEPARATOR.join(
            [
                sql.SQL("COALESCE(CAST({} AS TEXT), '<NULL>')::TEXT").format(
                    sql.Identifier(field.field_name)
                )
                for field in self.import_fields
            ]
        )

        query = sql.SQL(
            """WITH subq AS (SELECT r.id,  {} AS upsert_value FROM {} r WHERE NOT trashed)
                INSERT INTO table_upsert_indexes (id, upsert_value, group_index)
                SELECT id, upsert_value, RANK()
                        OVER (PARTITION BY upsert_value ORDER BY id, upsert_value )
                        AS group_index
                FROM subq ORDER BY id """
        ).format(columns, sql.Identifier(self.table_name))  # noqa: S608

        self.execute(query)

    def insert_imported_values(self):
        """
        Builds and executes bulk insert queries for upsert comparison values
        from import data.
        """

        for _chunk in chunks(enumerate(self.upsert_values), self.PER_CHUNK):
            # put all params (processed values) for the query into a container
            query_params = []
            rows_query = []
            for rowidx, row in _chunk:
                # per-row insert query
                query_params.append(rowidx)
                row_to_add = sql.SQL("({}, {})").format(
                    sql.Placeholder(),
                    merge_values_expression(row, self.import_fields, query_params),
                )
                rows_query.append(row_to_add)

            rows_placeholder = sql.SQL(",\n").join(rows_query)
            script_template = sql.SQL(
                "INSERT INTO table_import (id, upsert_value) VALUES {};"
            ).format(rows_placeholder)  # noqa: S608
            self.execute(script_template, query_params)

    def calculate_map(self) -> list[tuple[int, int]]:
        """
        Calculates a map between imported row index -> table row id
        that can be used to detect if a row that is imported should be updated
        (mapping exists) or inserted as a new one.
        """

        q = sql.SQL(
            """
        SELECT t.id, i.id
            FROM table_upsert_indexes t
            JOIN table_import_indexes i
                ON (i.upsert_value = t.upsert_value
                    AND i.group_index = t.group_index);
        """
        )
        return self.execute(q).fetchall()
