from abc import ABC
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from django.contrib.auth.models import AbstractUser

from baserow.core.formula.runtime_formula_context import RuntimeFormulaContext
from baserow.core.services.models import Service
from baserow.core.services.types import RuntimeFormulaContextSubClass
from baserow.core.services.utils import ServiceAdhocRefinements

if TYPE_CHECKING:
    from baserow.core.models import Workspace


class DispatchContext(RuntimeFormulaContext, ABC):
    own_properties = [
        "only_record_id",
        "update_sample_data_for",
        "use_sample_data",
        "keep_sample_data_on_error",
        "force_outputs",
        "event_payload",
        "actor",
        "workspace",
        "resolved_values",
        "test_values",
    ]

    """
    Should return the record id requested for the given service. Used by list
    services to select only one record. For instance by the builder current record
    data provider to narrow down the result of a list service.
    """
    only_record_id = None

    # Whether this context's caller dispatches outside of the savepoint the
    # dispatch itself opens. An external service then sends its request after
    # that savepoint closes, rather than inside it, so a slow endpoint holds
    # no connection open for its wait; if the caller already had a
    # transaction open of its own, it stays open regardless. False by
    # default: builder, automation and dashboard dispatch inside a
    # transaction of their own, where leaving the savepoint gains nothing.
    sends_external_calls_outside_transaction = False

    # How many of its timeouts an external request may take in all, from
    # connecting to the last byte of the body. Builder and automation set two:
    # they have always given the answer and the body a whole timeout each, and
    # endpoints that use both keep working.
    external_request_timeouts = 1

    # Whether an external request only follows a redirect that stays on its
    # host, without going from https to http. Its headers and body would go
    # along to wherever the redirect points, unseen by whoever approved where
    # the request goes. False by default: builder and automation follow every
    # redirect, as they always have.
    redirects_stay_on_host = False

    # Whether an external request refuses private addresses even when the
    # instance allows them, for an address a model picked rather than one a
    # person typed.
    refuse_private_addresses = False

    # What the changes of this context's dispatches are reported as made by.
    action_source: Optional[str] = None

    def get_sample_data_table_ids(self, service: Service) -> Optional[List[int]]:
        """
        The IDs of the database tables the sample data about to be stored for the
        service is built from, so that who may see it can be decided from them
        later. None when the context can't tell, which is what a context that
        doesn't read data of other services gives.

        :param service: The specific service whose sample data is stored.
        """

        return None

    def __init__(
        self,
        workspace: Optional["Workspace"] = None,
        only_record_id=None,
        event_payload: Any = None,
        update_sample_data_for: Optional[List[Service]] = None,
        use_sample_data: bool = False,
        keep_sample_data_on_error: bool = False,
        force_outputs: Dict[int, str] = None,
        actor: Optional[AbstractUser] = None,
        resolved_values: Optional[Dict[int, Dict[str, Any]]] = None,
        test_values: Optional[Dict[int, Dict[str, Any]]] = None,
    ):
        """
        This abstract base class provides context needed by specific
        services when they are dispatched during service execution.

        :param only_record_id: Filters a queryset by a specific ID.
        :param event_payload: The event data for an optional trigger if any.
        :param update_sample_data_for: Updates the sample_data for only the
            provided services. Used in conjunction with use_sample_data.
        :param use_sample_data: Whether to use or update the sample_data.
        :param keep_sample_data_on_error: When a dispatch that updates the
            sample_data fails, keep the sample_data it had rather than storing
            the error in its place. For services whose schema is read from the
            sample_data, so that one failed attempt doesn't empty the schema.
        :param force_outputs: Mapping of service IDs and previous service
            outputs. Can be used to force a specific service to be dispatched.
        :param actor: The user this dispatch acts as, for services that have no
            integration to supply one.
        :param workspace: The workspace this dispatch is running in.
        :param resolved_values: Mapping of service IDs and the formula values
            already resolved for them. Such a service is dispatched with these
            values rather than resolving its formulas again, so that what was
            shown before the dispatch is exactly what it sends.
        :param test_values: Mapping of service IDs and values typed in to test
            them. Each stands in for the formula its service type maps its key
            to, for that dispatch only. See `ServiceType.get_test_value_keys`.
        """

        self.cache = {}  # can be used by data providers to save queries
        self.only_record_id = only_record_id
        self.update_sample_data_for = update_sample_data_for
        self.use_sample_data = use_sample_data
        self.keep_sample_data_on_error = keep_sample_data_on_error
        self.force_outputs = force_outputs
        self.event_payload = event_payload
        self.actor = actor
        self.workspace = workspace
        self.resolved_values = resolved_values
        self.test_values = test_values
        super().__init__()

    # Contexts with a viewer timezone can interpret a plain ISO date in a
    # service filter as a calendar day in the target field's local time.
    runtime_filter_timezone: str | None = None

    def get_runtime_filters(self, service: Service) -> list[dict]:
        """Return additional groups applied with AND after the stored service filters."""
        return []

    def range(self, service: Service) -> tuple[int, int | None]:
        """
        Should return the pagination requested for the given service. Defaults to
        the first page at the service's own default size, which suits every
        context that has no pagination surface of its own.

        :params service: The service we want the pagination for.
        :return: a tuple were the first value is the offset to apply and the second
          value is the count of records to return. The count can be None it which case
          the default number of record should be returned.
        """

        return 0, None

    def clone(self, **kwargs) -> RuntimeFormulaContextSubClass:
        """
        Return a new DispatchContext instance cloned from the current context, without
        losing the original cached data and call stack but updating some properties.
        """

        new_values = {}
        for prop in self.own_properties:
            new_values[prop] = getattr(self, prop)
        new_values.update(kwargs)

        new_context = self.__class__(**new_values)
        new_context.cache = {**self.cache}
        new_context.call_stack = set(self.call_stack)

        return new_context

    def is_adhoc_refinable(self, service: Service) -> bool:
        """
        Responsible for returning whether the request's adhoc refinements
        (search, filters and sortings) may be applied when dispatching the
        given service. By default they apply to every dispatched service,
        but subclasses can restrict them to the service the request actually
        targets, so that refinements don't leak into nested dispatches (e.g.
        a data source referenced by another data source's filter formula).

        :param service: The service that is currently being dispatched.
        :return: Whether adhoc refinements may be applied to this service.
        """

        return True

    @property
    def is_publicly_searchable(self) -> bool:
        """
        Responsible for returning whether external service visitors
        can apply search or not. Defaults to False, only contexts with a public
        surface can opt in.
        """

        return False

    def search_query(self) -> Optional[str]:
        """
        Responsible for returning the on-demand search query, depending
        on which module the `DispatchContext` is used by.
        """

        return None

    def searchable_fields(self) -> List[str]:
        """
        Responsible for returning the on-demand searchable fields, depending
        on which module the `DispatchContext` is used by.
        """

        return []

    @property
    def is_publicly_filterable(self) -> bool:
        """
        Responsible for returning whether external service visitors
        can apply filters or not. Defaults to False, only contexts with a public
        surface can opt in.
        """

        return False

    def filters(self) -> Optional[str]:
        """
        Responsible for returning the on-demand filters, depending
        on which module the `DispatchContext` is used by.
        """

        return None

    @property
    def is_publicly_sortable(self) -> bool:
        """
        Responsible for returning whether external service visitors
        can apply sortings or not. Defaults to False, only contexts with a public
        surface can opt in.
        """

        return False

    def sortings(self) -> Optional[str]:
        """
        Responsible for returning the on-demand sortings, depending
        on which module the `DispatchContext` is used by.
        """

        return None

    @property
    def public_allowed_properties(self) -> Optional[Dict[str, Dict[int, List[str]]]]:
        """
        Return a Dict where keys are ["all", "external", "internal"] and values
        dicts. The internal dicts' keys are Service IDs and values are a list
        of Data Source field names.

        Returns None if public_allowed_properties shouldn't be included in the dispatch
        context. This is mainly to support a feature flag for this new feature.

        The field names are used to improve the security of the backend by
        ensuring only the minimum necessary data is exposed to the frontend.

        It is used to restrict the queryset as well as to discern which Data
        Source fields are external and safe (user facing) vs internal and
        sensitive (required only by the backend).
        """

        return None

    def validate_filter_search_sort_fields(
        self, fields: List[str], refinement: ServiceAdhocRefinements
    ):
        """
        Responsible for ensuring that all fields present in `fields`
        are allowed as a refinement for the given `refinement`. For example,
        if the `refinement` is `FILTER`, then all fields in `fields` need
        to be filterable.

        Only reachable when the context declares itself publicly filterable,
        sortable or searchable, so the default raises: a context that opts into
        ad hoc refinements has to say which fields are allowed rather than
        silently accepting every field.

        :param fields: The fields to validate.
        :param refinement: The refinement to validate.
        """

        raise NotImplementedError(
            f"{self.__class__.__name__} allows ad hoc refinements but doesn't "
            "validate the fields they point at."
        )
