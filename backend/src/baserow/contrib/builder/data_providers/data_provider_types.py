import re
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Union

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils.translation import gettext as _

from rest_framework import serializers

from baserow.contrib.builder.data_providers.path_context import (
    FormulaPathNotReadable,
    data_source_path_problem,
    full_path,
    listed,
    listed_fields,
    matches_schema,
    path_context_of,
    raise_if_unreadable,
)
from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.data_sources.exceptions import DataSourceDoesNotExist
from baserow.contrib.builder.data_sources.handler import DataSourceHandler
from baserow.contrib.builder.elements.exceptions import (
    ElementDoesNotExist,
    ElementImproperlyConfigured,
)
from baserow.contrib.builder.elements.handler import ElementHandler
from baserow.contrib.builder.elements.mixins import (
    CollectionElementTypeMixin,
    FormElementTypeMixin,
)
from baserow.contrib.builder.elements.models import Element, FormElement
from baserow.contrib.builder.elements.permission_manager import (
    ElementVisibilityPermissionManager,
)
from baserow.contrib.builder.workflow_actions.handler import (
    BuilderWorkflowActionHandler,
)
from baserow.contrib.builder.workflow_actions.models import EventTypes
from baserow.core.formula import resolve_formula
from baserow.core.formula.exceptions import (
    InvalidFormulaContext,
    InvalidFormulaContextContent,
    InvalidRuntimeFormula,
)
from baserow.core.formula.parser.exceptions import BaserowFormulaSyntaxError
from baserow.core.formula.registries import (
    DataProviderType,
    formula_runtime_function_registry,
)
from baserow.core.formula.validator import ensure_boolean
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.types import DispatchResult
from baserow.core.user_sources.constants import DEFAULT_USER_ROLE_PREFIX
from baserow.core.user_sources.user_source_user import UserSourceUser
from baserow.core.utils import get_value_at_path
from baserow.core.workflow_actions.exceptions import WorkflowActionDoesNotExist
from baserow.core.workflow_actions.models import WorkflowAction

RE_DEFAULT_ROLE = re.compile(rf"{DEFAULT_USER_ROLE_PREFIX}(\d+)")

# The IDs of the elements whose visibility condition is being resolved, used to
# detect visibility conditions which depend on themselves.
_visibility_check_in_progress: ContextVar[frozenset[int]] = ContextVar(
    "_visibility_check_in_progress", default=frozenset()
)

# The IDs of the form elements whose value is being validated, used to detect
# form elements whose validation depends on their own value.
_form_data_validation_in_progress: ContextVar[frozenset[int]] = ContextVar(
    "_form_data_validation_in_progress", default=frozenset()
)


class BuilderDataProviderType(DataProviderType):
    def get_request_serializer(self):
        """
        Returns the serializer used to parse data for this data provider.
        """

        return serializers.DictField(
            help_text="Data for this provider.", required=False, allow_null=True
        )


class PageParameterDataProviderType(BuilderDataProviderType):
    """
    This data provider reads page parameter information from the data sent by the
    frontend during the dispatch. The data are then available for the formulas.
    """

    type = "page_parameter"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a parameter the page doesn't have, when the page is known.

        :raises FormulaPathNotReadable: When the path names no parameter of it.
        """

        context = path_context_of(validation_context)
        if context is not None and (not path or path[0] not in context.page_parameters):
            raise FormulaPathNotReadable(
                f"'{full_path(self.type, path)}' doesn't name a page parameter of "
                f"this page. Its page parameters: {listed(context.page_parameters)}."
            )
        return True

    def get_data_chunk(
        self, dispatch_context: BuilderDispatchContext, path: List[str]
    ) -> Union[int, str]:
        """
        When a page parameter is read, returns the value previously saved from the
        request object.
        """

        if len(path) != 1:
            return None

        first_part = path[0]

        return dispatch_context.request_data.get("page_parameter", {}).get(
            first_part, None
        )


class FormDataProviderType(BuilderDataProviderType):
    type = "form_data"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        When the page is known, refuses a form input the page doesn't have, and
        every form input when the formula is on the shared page. In a form
        element's own formula, it also refuses the element itself and the inputs
        placed after it.

        :raises FormulaPathNotReadable: When the input can't be read there.
        """

        context = path_context_of(validation_context)
        if context is None:
            return True
        full = full_path(self.type, path)
        if context.page_shared:
            raise FormulaPathNotReadable(
                f"'{full}' can't be read: items on the shared page, like a form in a "
                "header, can't read form inputs."
            )
        if path and path[0] in context.later_form_inputs:
            raise FormulaPathNotReadable(
                f"'{full}' can't be read: a form element reads only the form "
                "elements placed before it. Those before it: "
                f"{listed(context.form_inputs)}."
            )
        if not path or path[0] not in context.form_inputs:
            raise FormulaPathNotReadable(
                f"'{full}' doesn't name a form element of this page. "
                f"Its form elements: {listed(context.form_inputs)}."
            )
        return True

    def _get_form_element(
        self, element_id: int, dispatch_context: BuilderDispatchContext
    ) -> FormElement:
        """
        Returns the form element, if it's on the page in context or on the shared page
        of the same builder.

        :param element_id: The ID of the form element.
        :param dispatch_context: The dispatch context the page is read from.
        :raises InvalidRuntimeFormula: If there is no such element on these pages.
        :return: The specific form element.
        """

        page = dispatch_context.page

        try:
            return ElementHandler().get_element(
                element_id,
                base_queryset=Element.objects.filter(
                    Q(page_id=page.id)
                    | Q(page__builder_id=page.builder_id, page__shared=True)
                ),
            )
        except ElementDoesNotExist as exc:
            raise InvalidRuntimeFormula() from exc

    def validate_data_chunk(
        self, element_id: str, data_chunk: Any, dispatch_context: DispatchContext
    ):
        """
        :param element_id: The ID of the element we're validating.
        :param data_chunk: The form data value which we're validating.
        :raises InvalidFormulaContextContent: if the validation fails.
        :raises InvalidRuntimeFormula: if the element isn't available on the page, is
            misconfigured, or if its validation depends on its own value.
        """

        element = self._get_form_element(element_id, dispatch_context)
        element_type: FormElementTypeMixin = element.get_type()  # type: ignore

        if element.id in _form_data_validation_in_progress.get():
            # Validating the value resolves formulas of the element, like the
            # options of a choice, and they read this value again, directly or
            # through another form element, so the validation would never end.
            raise InvalidRuntimeFormula(
                f"The form element with ID {element.id} of "
                f"type {element_type.type} is misconfigured: its value depends on "
                "itself, directly or through another form element"
            )

        try:
            token = _form_data_validation_in_progress.set(
                _form_data_validation_in_progress.get() | {element.id}
            )
            try:
                return element_type.is_valid(element, data_chunk, dispatch_context)
            finally:
                _form_data_validation_in_progress.reset(token)
        except ElementImproperlyConfigured as exc:
            raise InvalidRuntimeFormula(
                f"The form element with ID {element.id} of "
                f"type {element_type.type} is misconfigured: {str(exc)}"
            ) from exc

        except (TypeError, ValueError) as exc:
            # The frontend doesn't validate form fields hidden by a visibility
            # condition, so an invalid value (e.g. an empty required field) is
            # expected for them and is discarded instead of failing the dispatch.
            if not self._is_element_visible(element, dispatch_context):
                return None
            raise InvalidFormulaContextContent(str(exc)) from exc

    def _is_element_visible(
        self, element: FormElement, dispatch_context: DispatchContext
    ) -> bool:
        """
        Returns whether the element is visible to the current user, as the
        frontend decides it: the element and all its ancestors must be visible
        to the user's login state and role, and pass their visibility condition.
        If a condition can't be resolved, the element is considered visible so
        that the form data is still validated.

        :param element: The form element to check.
        :param dispatch_context: The dispatch context used to resolve the
            visibility conditions.
        :return: False if the element or one of its ancestors is hidden from the
            current user, True otherwise.
        """

        request = getattr(dispatch_context, "request", None)
        user_source_user = getattr(request, "user_source_user", None)
        if (
            user_source_user is not None
            and not ElementVisibilityPermissionManager().actor_can_view_element(
                user_source_user, element
            )
        ):
            return False

        current_element = element
        while current_element is not None:
            if current_element.id in _visibility_check_in_progress.get():
                # The visibility condition references itself, directly or
                # through another form element, so we can't evaluate it.
                return True

            condition = current_element.visibility_condition
            if condition and condition["formula"]:
                token = _visibility_check_in_progress.set(
                    _visibility_check_in_progress.get() | {current_element.id}
                )
                try:
                    is_visible = ensure_boolean(
                        resolve_formula(
                            condition,
                            formula_runtime_function_registry,
                            dispatch_context.clone(),
                        ),
                        strict=False,
                    )
                except Exception:
                    return True
                finally:
                    _visibility_check_in_progress.reset(token)

                if not is_visible:
                    return False

            current_element = current_element.parent_element

        return True

    def get_data_chunk(self, dispatch_context: DispatchContext, path: List[str]):
        # The path can come in two lengths:
        # - 1: The field id alone, if it's single-valued.
        # - 2a: The field id and '*', if it's multivalued.
        # - 2b: The field id and an index, if it's multivalued,
        #   but we're picking a single item.
        # Any other length is not supported and results in a None return.
        if not path or len(path) > 2:
            return None

        element_id = path[0]
        data_chunk = get_value_at_path(
            dispatch_context.request_data.get("form_data", {}), path
        )

        return self.validate_data_chunk(int(element_id), data_chunk, dispatch_context)

    def import_path(self, path, id_mapping, **kwargs):
        """
        Update the form element id of the path.

        :param path: the path part list.
        :param id_mapping: The id_mapping of the process import.
        :return: The updated path.
        """

        form_element_id, *rest = path

        if "builder_page_elements" in id_mapping:
            form_element_id = id_mapping["builder_page_elements"].get(
                int(form_element_id), form_element_id
            )

        return [str(form_element_id), *rest]


class DataSourceDataProviderType(BuilderDataProviderType):
    """
    The data source provider can read data from registered page data sources.
    """

    type = "data_source"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a data source the page doesn't have, or a value it doesn't return,
        when the page is known.

        :raises FormulaPathNotReadable: When the path can't be read there.
        """

        context = path_context_of(validation_context)
        if context is not None:
            raise_if_unreadable(data_source_path_problem(self.type, path, context))
        return True

    def get_request_serializer(self):
        from baserow.contrib.builder.api.data_providers.serializers import (
            DispatchDataSourceDataSourceContextSerializer,
        )

        return DispatchDataSourceDataSourceContextSerializer(
            required=False,
            default={},
            allow_null=True,
            help_text="The data source dispatch data.",
        )

    def get_data_chunk(self, dispatch_context: BuilderDispatchContext, path: List[str]):
        """Load a data chunk from a datasource of the page in context."""

        data_source_id, *rest = path

        try:
            data_source = DataSourceHandler().get_data_source_with_cache(
                dispatch_context.page, int(data_source_id)
            )
        except DataSourceDoesNotExist as exc:
            # The data source has probably been deleted
            raise InvalidRuntimeFormula() from exc

        dispatch_result = DataSourceHandler().dispatch_data_source(
            data_source, dispatch_context
        )

        service = data_source.service.specific
        return service.get_type().get_result_value(service, dispatch_result, rest)

    def import_path(self, path, id_mapping, **kwargs):
        """
        Update the data_source_id of the path and also apply the data_source type
        update when importing a path.

        :param path: the path part list.
        :param id_mapping: The id_mapping of the process import.
        :return: The updated path.
        """

        data_source_id, *rest = path

        if "builder_data_sources" in id_mapping:
            try:
                data_source_id = id_mapping["builder_data_sources"][int(data_source_id)]
                data_source = DataSourceHandler().get_data_source(
                    data_source_id, with_cache=True
                )
            except (KeyError, DataSourceDoesNotExist):
                # The data source have probably been deleted so we return the
                # initial path
                return [str(data_source_id), *rest]

            if data_source.service is None:
                # The data source has no service type selected, so there is
                # nothing to remap the path against.
                return [str(data_source_id), *rest]

            service_type = data_source.service.specific.get_type()
            rest = service_type.import_path(rest, id_mapping)

        return [str(data_source_id), *rest]

    def extract_properties(self, path: List[str], **kwargs) -> Dict[str, List[str]]:
        """
        Given a list of formula path parts, call the ServiceType's
        extract_properties() method and return a dict where the keys are the
        Service IDs and the values are the field names.

        E.g. given that path is: ['96', 'field_5191'] or ['86', '1', 'field_2345'],
        returns {42: ['field_5191']}.
        """

        if not path:
            return {}

        _data_source_id, *rest = path
        try:
            data_source_id = int(_data_source_id)
        except ValueError:
            return {}

        try:
            data_source = DataSourceHandler().get_data_source(
                data_source_id, with_cache=True
            )
        except DataSourceDoesNotExist as exc:
            # The data source has probably been deleted
            raise InvalidRuntimeFormula() from exc

        service = data_source.service.specific
        service_type = service.get_type()

        if service_type.returns_list(service):
            if rest:
                # We remove the row id from the path
                _, *rest = rest

        return {
            data_source.service_id: service_type.extract_properties(
                data_source.service.specific, rest, **kwargs
            )
        }


class DataSourceContextDataProviderType(BuilderDataProviderType):
    """
    The data source context provider provides extra metadata related to the data source.
    """

    type = "data_source_context"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a data source the page doesn't have, when the page is known.

        :raises FormulaPathNotReadable: When the path can't be read there.
        """

        context = path_context_of(validation_context)
        if context is not None:
            raise_if_unreadable(
                data_source_path_problem(self.type, path, context, check_schema=False)
            )
        return True

    def get_data_chunk(self, dispatch_context: BuilderDispatchContext, path: List[str]):
        """Load a data chunk from a datasource of the page in context."""

        data_source_id, *rest = path

        try:
            data_source = DataSourceHandler().get_data_source_with_cache(
                dispatch_context.page, int(data_source_id)
            )
        except DataSourceDoesNotExist as exc:
            # The data source has probably been deleted
            raise InvalidRuntimeFormula() from exc

        service_type = data_source.service.get_type()
        context_data = service_type.get_context_data(data_source.service)

        return get_value_at_path(context_data, rest)

    def import_path(self, path: List[str], id_mapping: Dict, **kwargs):
        """
        Update the data_source_id of the path, similar to
        `DataSourceDataProviderType.import_path.`
        """

        data_source_id, *rest = path

        if "builder_data_sources" in id_mapping:
            try:
                data_source_id = id_mapping["builder_data_sources"][int(data_source_id)]
                data_source = DataSourceHandler().get_data_source(
                    data_source_id, with_cache=True
                )
            except (KeyError, DataSourceDoesNotExist):
                # The data source have probably been deleted, so we return the
                # initial path
                return [str(data_source_id), *rest]

            if data_source.service is None:
                # The data source has no service type selected, so there is
                # nothing to remap the path against.
                return [str(data_source_id), *rest]

            service_type = data_source.service.specific.get_type()
            rest = service_type.import_context_path(rest, id_mapping)

        return [str(data_source_id), *rest]

    def extract_properties(self, path: List[str], **kwargs) -> Dict[str, List[str]]:
        """
        Given a list of formula path parts, call the ServiceType's
        extract_properties() method and return a dict where the keys are the
        Service IDs and the values are the field names.

        E.g. given that path is: ['1', 'field_5191'], returns
        {1: ['field_5191']}.
        """

        if not path:
            return {}

        _data_source_id, *rest = path
        try:
            data_source_id = int(_data_source_id)
        except ValueError:
            return {}

        try:
            data_source = DataSourceHandler().get_data_source(
                data_source_id, with_cache=True
            )
        except DataSourceDoesNotExist as exc:
            # The data source has probably been deleted
            raise InvalidRuntimeFormula() from exc

        service_type = data_source.service.specific.get_type()

        return {
            data_source.service_id: service_type.extract_properties(
                data_source.service.specific, rest, **kwargs
            )
        }


class CurrentRecordDataProviderType(BuilderDataProviderType):
    """
    The frontend data provider to get the current row content
    """

    type = "current_record"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a read outside a repeat or table with a data source, or of a value
        its rows don't have, when the place of the formula is known.

        :raises FormulaPathNotReadable: When the path can't be read there.
        """

        context = path_context_of(validation_context)
        if context is None:
            return True
        full = full_path(self.type, path)
        if not context.in_collection:
            raise FormulaPathNotReadable(
                f"'{full}' can only be read inside a repeat or a table."
            )
        if context.in_unbound_collection:
            raise FormulaPathNotReadable(
                f"'{full}' can't be read: the repeat or table around it has no "
                "data source."
            )
        if not context.current_record_is_row or path == ["__idx__"]:
            return True
        data_source = context.data_sources.get(context.current_record)
        schema = data_source["schema"] if data_source else None
        if schema is None or matches_schema(path, schema.get("items", schema)):
            return True
        raise FormulaPathNotReadable(
            f"'{full}' is not something a row of data source "
            f"{context.current_record} ('{data_source['name']}') has. Its fields: "
            f"{listed_fields(schema)}."
        )

    def get_data_chunk(self, dispatch_context: BuilderDispatchContext, path: List[str]):
        """
        Get the current record data from the request data.

        :param dispatch_context: The dispatch context.
        :param path: The path to the data.
        :return: The data at the path.
        """

        try:
            current_record_data = dispatch_context.request_data["current_record"]
            index_path = current_record_data["index_path"]
        except KeyError:
            return None
        if not index_path:
            return None

        # If we want the current record index, and nothing else, then
        # return the `current_record` from the dispatch context. The
        # index isn't a value that can be returned by the data source
        # provider's `get_data_chunk`.
        if len(path) == 1 and path[0] == "__idx__":
            return index_path[-1]

        current_record_id = current_record_data.get("record_id")
        if dispatch_context.workflow_action is None:
            return None

        element = dispatch_context.workflow_action.element
        ancestors = ElementHandler().get_ancestors(element, element.page)
        # A form change reads the enclosing row, not the selector's option rows.
        collections = (
            ancestors
            if dispatch_context.workflow_action.event == EventTypes.CHANGE
            else [element, *ancestors]
        )
        collections = [
            ancestor.specific
            for ancestor in collections
            if isinstance(ancestor.get_type(), CollectionElementTypeMixin)
        ]
        source_index = next(
            (i for i, ancestor in enumerate(collections) if ancestor.data_source_id),
            None,
        )
        if source_index is None:
            return None

        # The closest collection can use a property of an ancestor's data source
        # instead of owning a data source. Preserve that property/index path when
        # resolving the clicked row on the backend.
        collections = list(reversed(collections[: source_index + 1]))
        if len(index_path) < len(collections):
            return None
        index_path = index_path[-len(collections) :]
        nested_path = []
        for collection, index in zip(collections, index_path):
            # A single-row source can expose a list through its own property.
            # Its selected index is needed just like the index of a nested
            # collection that follows a property on an ancestor.
            if collection is collections[0] and not collection.schema_property:
                continue
            if not collection.schema_property:
                return None
            nested_path.extend([collection.schema_property, str(index)])

        data_source_id = collections[0].data_source_id
        data_source = DataSourceHandler().get_data_source_with_cache(
            dispatch_context.page, data_source_id
        )
        service = data_source.service.specific
        returns_list = service.get_type().returns_list(service)
        source_path = ["0"] if returns_list else []

        if returns_list:
            if current_record_id is None:
                return None
            # Narrow down a list source to its selected record. A single-row
            # source already selects its own row and needs no record ID.
            dispatch_context = dispatch_context.clone(
                offset=0,
                count=1,
                only_record_id=current_record_id,
            )

        return DataSourceDataProviderType().get_data_chunk(
            dispatch_context, [data_source_id, *source_path, *nested_path, *path]
        )

    def import_path(self, path, id_mapping, data_source_id=None, **kwargs):
        """
        Applies the updates of the related data_source.

        :param path: the path part list.
        :param id_mapping: The id_mapping of the process import.
        :param data_source_id: The id of the data_source related to this data provider.
        :return: The updated path.
        """

        # We don't need to import the row index (__idx__)
        if len(path) == 1 and path[0] == "__idx__":
            return path

        if not data_source_id:
            return path

        try:
            data_source = DataSourceHandler().get_data_source(
                data_source_id, with_cache=True
            )
        except DataSourceDoesNotExist:
            # The data source has probably been trashed/deleted; leave the path
            # unchanged, consistent with the other data provider `import_path`
            # implementations above.
            return path
        if data_source.service is None:
            # The data source has no service type selected, so there is nothing
            # to remap the path against.
            return path
        service_type = data_source.service.specific.get_type()
        # Here we add a fake row part to make it match the usual shape for this path
        _, *rest = service_type.import_path([0, *path], id_mapping)

        return rest

    def extract_properties(
        self,
        path: List[str],
        data_source_id: Optional[int] = None,
        schema_property: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, List[str]]:
        """
        Given a list of formula path parts, call the ServiceType's
        extract_properties() method and return a dict where the keys are the
        Service IDs and the values are the field names.

        E.g. given that path is: ['96', '1', 'field_5191'], returns
        {1: ['field_5191']}.
        """

        if not path:
            return {}

        if data_source_id is None:
            return {}

        try:
            data_source = DataSourceHandler().get_data_source(
                data_source_id, with_cache=True
            )
        except DataSourceDoesNotExist as exc:
            # The data source is probably not accessible so we raise an invalid formula
            raise InvalidRuntimeFormula() from exc

        service = data_source.service.specific
        service_type = service.get_type()

        if service_type.returns_list(service):
            if schema_property:
                path = [schema_property, *path]
        else:
            # Current Record could also use Get Row service type (via Repeat
            # element), so we need to add the field name if it is available.
            if not schema_property:
                return {}
            else:
                path = [schema_property, *path]

        return {
            data_source.service_id: service_type.extract_properties(
                data_source.service.specific, path, **kwargs
            )
        }


class PreviousActionProviderType(BuilderDataProviderType):
    """
    The previous action provider can read data from registered page workflow actions.
    """

    type = "previous_action"

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a read outside a workflow action, when the place of the formula is
        known.

        :raises FormulaPathNotReadable: When the formula isn't in an action.
        """

        context = path_context_of(validation_context)
        if context is not None and not context.allow_previous_action:
            raise FormulaPathNotReadable(
                f"'{full_path(self.type, path)}' can only be read in a workflow action."
            )
        return True

    def get_dispatch_action_cache_key(self, dispatch_id: str, action_id: int) -> str:
        """
        Return a unique string to key the intermediate dispatch results in
        the cache.
        """

        return f"builder_dispatch_action_{dispatch_id}_{action_id}"

    def get_data_chunk(self, dispatch_context: DispatchContext, path: List[str]):
        previous_action_id, *rest = path

        previous_action_results = dispatch_context.request_data.get(
            "previous_action", {}
        )

        if previous_action_id not in previous_action_results:
            message = "The previous action id is not present in the dispatch context"
            raise InvalidFormulaContext(message)

        if "current_dispatch_id" not in previous_action_results:
            message = "The dispatch id is missing in the dispatch context"
            raise InvalidFormulaContext(message)

        dispatch_id = previous_action_results.get("current_dispatch_id")

        workflow_action = BuilderWorkflowActionHandler().get_workflow_action(
            previous_action_id
        )

        # Only results of actions in the same application are available.
        page = dispatch_context.page
        if (
            workflow_action.page_id != page.id
            and workflow_action.page.builder_id != page.builder_id
        ):
            raise WorkflowActionDoesNotExist()

        if getattr(workflow_action.get_type(), "is_server_workflow", False):
            # If the previous action was a server action we get the previous result
            # from the cache instead
            cache_key = self.get_dispatch_action_cache_key(
                dispatch_id, workflow_action.id
            )
            dispatch_result = cache.get(cache_key)
            service = workflow_action.service.specific
            return service.get_type().get_result_value(service, dispatch_result, rest)

        # Frontend actions
        return get_value_at_path(previous_action_results[previous_action_id], rest)

    def post_dispatch(
        self,
        dispatch_context: DispatchContext,
        workflow_action: WorkflowAction,
        dispatch_result: DispatchResult,
    ) -> None:
        """
        If the current_dispatch_id exists in the request data, create a unique
        cache key and store the result in the cache.

        The current_dispatch_id is used to keep track of results of chained
        workflow actions. For security reasons, the result of a workflow action
        is not returned to the frontend; it is instead stored in the cache. Should
        a subsequent workflow action require the result, it can fetch it from
        the cache.
        """

        if dispatch_id := dispatch_context.request_data.get("previous_action", {}).get(
            "current_dispatch_id"
        ):
            cache_key = self.get_dispatch_action_cache_key(
                dispatch_id, workflow_action.id
            )
            cache.set(
                cache_key,
                dispatch_result.data,
                timeout=settings.BUILDER_DISPATCH_ACTION_CACHE_TTL_SECONDS,
            )

    def import_path(self, path, id_mapping, **kwargs):
        workflow_action_id, *rest = path

        if "builder_workflow_actions" in id_mapping:
            try:
                workflow_action_id = id_mapping["builder_workflow_actions"][
                    int(workflow_action_id)
                ]
                workflow_action = BuilderWorkflowActionHandler().get_workflow_action(
                    workflow_action_id
                )
            except (KeyError, WorkflowActionDoesNotExist):
                return [str(workflow_action_id), *rest]

            service_type = workflow_action.service.specific.get_type()
            rest = service_type.import_path(rest, id_mapping)

        return [str(workflow_action_id), *rest]

    def extract_properties(
        self,
        path: List[str],
        **kwargs,
    ) -> Dict[str, List[str]]:
        """
        Given a formula path, validates that the Workflow Action is valid
        and returns a dict where the key is the Workflow Action's service ID
        and the value is a list of field names.

        E.g. supposing the original formula string is:
        'previous_action.456.field_1234', the `path` would be `['456', 'field_5769']`.

        If the workflow action's service ID is 123, the following would be
        returned: `{123: ['field_1234']}`.
        """

        if not path:
            return {}

        previous_id, *rest = path

        try:
            previous_id = int(previous_id)
        except ValueError:
            return {}

        try:
            previous_action = BuilderWorkflowActionHandler().get_workflow_action(
                previous_id
            )
        except WorkflowActionDoesNotExist as exc:
            raise InvalidRuntimeFormula() from exc

        service = previous_action.service.specific
        service_type = service.get_type()
        if service_type.returns_list(service) and rest:
            _, *rest = rest

        return {
            previous_action.service.id: service_type.extract_properties(
                previous_action.service.specific, rest, **kwargs
            )
        }


class UserDataProviderType(BuilderDataProviderType):
    """
    This data provider user the user in `request.user_source_user` to resolve formula
    paths. This property is injected into the request by the
    `baserow.api.user_sources.middleware.AddUserSourceUserMiddleware` django middleware.
    """

    type = "user"

    # What ``get_data_chunk`` exposes about the user.
    PROPERTIES = ("id", "email", "username", "role", "is_authenticated")

    def get_request_serializer(self):
        """
        Returns the serializer used to parse data for this data provider.
        """

        from baserow.contrib.builder.api.data_providers.serializers import (
            DispatchDataSourceUserContextSerializer,
        )

        return DispatchDataSourceUserContextSerializer(required=False, allow_null=True)

    def translate_default_user_role(self, user: UserSourceUser) -> str:
        """
        Returns the translated version of the user role if it is a default role,
        otherwise returns the same user_role back without any changes.
        """

        matches = RE_DEFAULT_ROLE.search(user.role)
        if not matches:
            return user.role

        return _("%(user_source_name)s member") % {
            "user_source_name": user.user_source.name
        }

    def get_data_chunk(self, dispatch_context: DispatchContext, path: List[str]):
        """
        Loads the user_source_user from the request object and expose it to the
        formulas.
        """

        user = dispatch_context.request.user_source_user

        is_authenticated = user.is_authenticated

        if is_authenticated:
            user = {
                "id": user.id,
                "email": user.email,
                "username": user.username,
                "role": self.translate_default_user_role(user),
            }
        else:
            user = {"id": 0, "username": "", "email": "", "role": ""}

        return get_value_at_path({"is_authenticated": is_authenticated, **user}, path)

    def is_valid(
        self, path: List[str], validation_context: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Refuses a property the user doesn't have, which would always render empty.

        :param path: The property, then nothing.
        :raises BaserowFormulaSyntaxError: When the path names another property.
        """

        if path and path[0] not in self.PROPERTIES:
            raise BaserowFormulaSyntaxError(
                f"The user has no '{path[0]}'. It has: {', '.join(self.PROPERTIES)}."
            )
        return True
