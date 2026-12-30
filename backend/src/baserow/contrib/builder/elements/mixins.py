from contextlib import ExitStack, contextmanager
from copy import deepcopy
from functools import cache
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    FrozenSet,
    Generator,
    List,
    Optional,
    Set,
    Tuple,
    Type,
)

from django.db import IntegrityError
from django.db.models import Model, Q
from django.utils.translation import gettext_lazy as _

from rest_framework import serializers
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.builder.api.elements.serializers import (
    CollectionElementPropertyOptionsSerializer,
    CollectionFieldSerializer,
)
from baserow.contrib.builder.data_sources.exceptions import DataSourceDoesNotExist
from baserow.contrib.builder.data_sources.handler import DataSourceHandler
from baserow.contrib.builder.elements.exceptions import (
    CollectionElementPropertyOptionsNotUnique,
    ElementNotMovable,
)
from baserow.contrib.builder.elements.handler import ElementHandler
from baserow.contrib.builder.elements.models import (
    CollectionElement,
    CollectionElementPropertyOptions,
    CollectionField,
    ContainerElement,
    Element,
    FormElement,
)
from baserow.contrib.builder.elements.registries import (
    collection_field_type_registry,
    element_type_registry,
)
from baserow.contrib.builder.elements.signals import elements_moved
from baserow.contrib.builder.elements.types import (
    CollectionElementSubClass,
    ElementSubClass,
)
from baserow.contrib.builder.pages.handler import PageHandler
from baserow.contrib.builder.types import ElementDict
from baserow.core.graph.types import GraphPointPosition, GraphPointPositionType
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.registries import service_type_registry
from baserow.core.utils import merge_dicts_no_duplicates


@cache
def get_value_names(model: Type[Model], excluded: FrozenSet[str]) -> Tuple[str, ...]:
    """
    Return the attribute names of a model's concrete fields, which the model takes
    as keyword arguments.

    :param model: The model.
    :param excluded: The names of the fields to leave out.
    :return: The attribute names, in field order.
    """

    return tuple(
        model_field.attname
        for model_field in model._meta.concrete_fields
        if model_field.name not in excluded
    )


def get_saved_values(instance: Model, excluded: FrozenSet[str]) -> Dict[str, Any]:
    """
    Return the values of a model instance that recreate it when they're passed to
    the model, such as an element's fields or menu items, which an update deletes
    and creates again. Every concrete field is included, so a new one is kept too.

    :param instance: The saved instance.
    :param excluded: The names of the fields to leave out, like the id.
    :return: The values by attribute name, the uid as a string and JSON values as
        copies, so changing them doesn't change the instance.
    """

    return {
        name: str(instance.uid) if name == "uid" else deepcopy(getattr(instance, name))
        for name in get_value_names(type(instance), excluded)
    }


class ContainerElementTypeMixin:
    # Yes we're a container.
    is_container = True

    class SerializedDict(ElementDict):
        pass

    def get_places(self, instance: ContainerElement) -> Dict[str, Dict[str, str]]:
        """
        Returns the child slots available for this container element.
        """

        return {"": {"label": ""}}

    @contextmanager
    def wrap_move(
        self,
        element: ContainerElement,
        reference_element: Element | None,
        position: GraphPointPositionType,
        target_page,
        place_in_container: str,
    ) -> Generator[None, None, None]:
        """
        Check the container node is not moved inside itself.
        """

        if reference_element and element in reference_element.get_parent_points():
            raise ElementNotMovable("A container element cannot be moved inside itself")

        source_graph = element.page.get_graph()
        children_to_move = [
            (
                child.specific,
                source_graph.get_position(child)[2],
            )
            for child in Element.objects.only("page_id").filter(
                pk__in=[c.id for c in source_graph.get_children(element)]
            )
        ]

        with super().wrap_move(
            element,
            reference_element,
            position,
            target_page,
            place_in_container,
        ):
            with ExitStack() as child_move_stack:
                for child, child_place_in_container in children_to_move:
                    # Keep every child move wrapper active until all page
                    # updates are done, so their after-move hooks see the final
                    # moved state.
                    child_move_stack.enter_context(
                        child.get_type().wrap_move(
                            child,
                            None,
                            GraphPointPosition.SOUTH,
                            target_page,
                            child_place_in_container,
                        )
                    )

                yield

                target_page = element.page
                for child, _ in children_to_move:
                    if child.page_id != target_page.id:
                        child.page_id = target_page.id
                        child.save()
                        child.page = target_page

    @property
    def child_types_allowed(self) -> List[str]:
        """
        Lets you define which children types can be placed inside the container.

        By default, multi-page elements are not allowed inside any container.
        """

        return [
            element_type
            for element_type in element_type_registry.get_all()
            if not element_type.is_multi_page_element
        ]

    def get_new_place_in_container(
        self, container_element: ContainerElement, places_removed: List[str]
    ) -> Optional[str]:
        """
        Provides an alternative place that elements can move to when places in the
        container are removed.

        :param container_element: The container element that has places removed
        :param places_removed: The places that are being removed
        :return: The new place in the container the elements can be moved to
        """

        return None

    def get_places_in_container_removed(
        self, values: Dict, instance: ContainerElement
    ) -> List[str]:
        """
        This method defines what elements in the container have been removed preceding
        an update of hte container element.

        :param values: The new values that are being set
        :param instance: The current state of the element
        :return: The places in the container that have been removed
        """

        return []

    def prepare_value_for_db(
        self, values: Dict, instance: Optional[ContainerElement] = None
    ):
        if instance is not None:  # This is an update operation
            places_removed = self.get_places_in_container_removed(values, instance)

            if len(places_removed) > 0:
                instances_moved = ElementHandler().before_places_in_container_removed(
                    instance, places_removed
                )

                elements_moved.send(self, page=instance.page, elements=instances_moved)

        return super().prepare_value_for_db(values, instance)

    def validate_position_as_child(
        self, place_in_container: str, instance: ContainerElement
    ):
        """
        Validate that the place in container being set on a child is valid.

        :param place_in_container: The place in container being set
        :param instance: The instance of the container element
        :raises DRFValidationError: If the place in container is invalid
        """

        return True


class CollectionElementTypeMixin:
    is_collection_element = True

    # Three properties which define whether this collection element
    # is allowed to be publicly sortable, filterable and searchable
    # by page visitors. Can be overridden by subclasses to influence
    # whether page designers can flag collection elements and their
    # properties as sortable, filterable and searchable.
    is_publicly_sortable = True
    is_publicly_filterable = True
    is_publicly_searchable = True

    simple_formula_fields = ["button_load_more_label"]

    allowed_fields = [
        "data_source",
        "data_source_id",
        "items_per_page",
        "schema_property",
        "button_load_more_label",
    ]
    serializer_field_names = [
        "schema_property",
        "data_source_id",
        "items_per_page",
        "button_load_more_label",
        "property_options",
        "is_publicly_sortable",
        "is_publicly_filterable",
        "is_publicly_searchable",
    ]

    class SerializedDict(ElementDict):
        data_source_id: int
        items_per_page: int
        button_load_more_label: str
        schema_property: str
        property_options: List[Dict]

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).prefetch_related("property_options")

    def export_prepared_values(
        self,
        instance: CollectionElementSubClass,
        field_names: Optional[Collection[str]] = None,
    ):
        """
        Adds the property options, which are saved by `after_update`, so that undo
        and redo can restore them.
        """

        values = super().export_prepared_values(instance, field_names)
        if self.exports("property_options", field_names):
            values["property_options"] = [
                {
                    "schema_property": option.schema_property,
                    "searchable": option.searchable,
                    "filterable": option.filterable,
                    "sortable": option.sortable,
                }
                for option in sorted(
                    instance.property_options.all(), key=lambda option: option.id
                )
            ]
        return values

    def after_update(
        self, instance: CollectionElementSubClass, values, changes: Dict[str, Tuple]
    ):
        """
        After the element has been updated we need to update the property options.

        :param instance: The instance of the element that has been updated.
        :param values: The values that have been updated.
        :param changes: A dictionary containing all changes which were made to the
            collection element prior to `after_update` being called.
        :return: None
        """

        # Following a DataSource change, from one DataSource to another, we drop all
        # property options. This is due to the fact that the `schema_property` in the
        # property options are specific to that data source's schema.
        data_source_changed = "data_source" in changes

        if "property_options" in values or data_source_changed:
            instance.property_options.all().delete()
            try:
                CollectionElementPropertyOptions.objects.bulk_create(
                    [
                        CollectionElementPropertyOptions(
                            **option,
                            element=instance,
                        )
                        for option in values.get("property_options", [])
                    ]
                )
            except IntegrityError as e:
                if "unique constraint" in e.args[0]:
                    raise CollectionElementPropertyOptionsNotUnique()
                raise e

    @contextmanager
    def wrap_move(
        self,
        element: ElementSubClass,
        reference_element: Element | None,
        position: GraphPointPositionType,
        target_page,
        place_in_container: str,
    ) -> Generator[None, None, None]:
        """
        Unlink the data source if we moved to shared page and the data source isn't
        on shared page.
        """
        with super().wrap_move(
            element,
            reference_element,
            position,
            target_page,
            place_in_container,
        ):
            yield

        if (
            element.data_source_id is not None
            and element.page.id == element.page.builder.shared_page.id
        ):
            if element.data_source.page_id != element.page.builder.shared_page.id:
                element.property_options.all().delete()
                element.data_source_id = None
                element.schema_property = None
                element.save()

    @property
    def serializer_field_overrides(self):
        from baserow.core.formula.serializers import FormulaSerializerField

        return {
            "is_publicly_sortable": serializers.BooleanField(
                read_only=True,
                default=self.is_publicly_sortable,
                help_text="Whether this collection element is publicly sortable.",
            ),
            "is_publicly_filterable": serializers.BooleanField(
                read_only=True,
                default=self.is_publicly_filterable,
                help_text="Whether this collection element is publicly filterable.",
            ),
            "is_publicly_searchable": serializers.BooleanField(
                read_only=True,
                default=self.is_publicly_searchable,
                help_text="Whether this collection element is publicly searchable.",
            ),
            "data_source_id": serializers.IntegerField(
                allow_null=True,
                default=None,
                help_text=CollectionElement._meta.get_field("data_source").help_text,
                required=False,
            ),
            "schema_property": serializers.CharField(
                allow_null=True,
                default=None,
                help_text=CollectionElement._meta.get_field(
                    "schema_property"
                ).help_text,
                required=False,
            ),
            "items_per_page": serializers.IntegerField(
                default=20,
                help_text=CollectionElement._meta.get_field("items_per_page").help_text,
                min_value=0,
                required=False,
            ),
            "button_load_more_label": FormulaSerializerField(
                help_text=CollectionElement._meta.get_field(
                    "button_load_more_label"
                ).help_text,
                required=False,
            ),
            "property_options": CollectionElementPropertyOptionsSerializer(
                many=True,
                required=False,
                help_text="The schema property options that can be set for the collection element.",
            ),
        }

    def prepare_value_for_db(
        self, values: Dict, instance: Optional[CollectionElementSubClass] = None
    ):
        if "data_source_id" in values:
            data_source_id = values.pop("data_source_id")
            if data_source_id is not None:
                schema_property = values.get("schema_property", None)
                data_source = DataSourceHandler().get_data_source(data_source_id)
                if data_source.service:
                    service = data_source.service.specific
                    if service.get_type().returns_list(service) and schema_property:
                        raise DRFValidationError(
                            "Data sources which return multiple rows cannot be "
                            "used in conjunction with the schema property."
                        )
                else:
                    raise DRFValidationError(
                        f"Data source {data_source_id} is partially "
                        "configured and not ready for use."
                    )

                if instance:
                    element_page = instance.page
                else:
                    element_page = values["page"]

                # The data source must belong to the same element page or the shared
                # page.
                if data_source.page_id not in [
                    element_page.id,
                    element_page.builder.shared_page.id,
                ]:
                    raise RequestBodyValidationException(
                        {
                            "data_source_id": [
                                {
                                    "detail": "The provided data source is not "
                                    "available for this element.",
                                    "code": "invalid_data_source",
                                }
                            ]
                        }
                    )
                values["data_source"] = data_source
            else:
                values["data_source"] = None

        if "items_per_page" in values:
            data_source = values.get(
                "data_source", instance.data_source if instance else None
            )

            if (
                data_source
                and data_source.service
                and data_source.service.get_type().returns_list(
                    data_source.service.specific
                )
            ):
                max_count = data_source.service.get_type().get_max_result_limit(
                    data_source.service.specific
                )
            else:
                max_count = 20

            if max_count is not None and values["items_per_page"] > max_count:
                raise RequestBodyValidationException(
                    {
                        "items_per_page": [
                            {
                                "detail": f"Maximum allowed value is {max_count}",
                                "code": "invalid_value",
                            }
                        ]
                    }
                )

        return super().prepare_value_for_db(values, instance)

    def serialize_property(
        self,
        element: CollectionElementSubClass,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        You can customize the behavior of the serialization of a property with this
        hook.
        """

        if prop_name == "property_options":
            return [
                {
                    "schema_property": po.schema_property,
                    "filterable": po.filterable,
                    "sortable": po.sortable,
                    "searchable": po.searchable,
                }
                for po in element.property_options.all()
            ]

        return super().serialize_property(
            element,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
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
        if prop_name == "data_source_id" and value:
            # The element may still reference a data source that has since been
            # trashed (soft-deleted). Trashed data sources aren't serialized, so
            # they won't be in the mapping.
            try:
                data_sources = id_mapping["builder_data_sources"]
            except KeyError:
                # A full-application import (publish / duplicate-application) whose
                # page had no live data sources never creates this key, so the
                # dangling reference resolves to None. We index rather than `.get`
                # with a default so a `MirrorDict` id_mapping (same-instance paste /
                # duplicate) still maps the id to itself via its factory.
                return None
            return data_sources.get(value)

        return super().deserialize_property(
            prop_name,
            value,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

    def import_context_addition(self, instance: CollectionElement) -> Dict[str, int]:
        """
        Given a collection element, adds the `data_source_id` and `schema_property`
        to the import context.

        The data_source_id is not store in some formulas (current_record ones) so
        we need the generate this import context for all formulas of this element.
        """

        # If `instance` isn't a `CollectionElement`, it'll be because we just tried
        # to get the `import_context_addition` of a collection element, but it's a
        # child of a container. If that happens, just return a blank dict.
        instance = instance.specific
        if not isinstance(instance, CollectionElement):
            return {}

        # Fetch the parent element's import context, as we need to ensure
        # that if `instance` doesn't have a `data_source_id`, we can fall back
        # to the parent element's `data_source_id` instead.
        parent_results = (
            self.import_context_addition(instance.parent_element)
            if instance.parent_element_id
            else {}
        )

        results = {
            "data_source_id": instance.data_source_id
            or parent_results.get("data_source_id")
        }

        if instance.schema_property is not None:
            results["schema_property"] = instance.schema_property

        return results

    def before_import(
        self,
        serialized_values: Dict[str, Any],
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ) -> Optional[
        Callable[[CollectionElementSubClass, Dict[str, Any], Dict[str, Any]], None]
    ]:
        """
        Extracts property options before the element instance is created and returns
        a callback to import them once the import context is available.

        :param serialized_values: The serialized values of the element.
        :param id_mapping: A dictionary containing the mapping of the old and new ids.
        :param files_zip: The zip file containing the files that can be used.
        :param storage: The storage that can be used to store files.
        :param cache: A dictionary that can be used to cache data.
        :param kwargs: Additional keyword arguments.
        :return: A callable that imports the property options, or None if there is
            no deferred work.
        """

        property_options_values = serialized_values.pop("property_options", [])
        schema_property_value = serialized_values.get("schema_property")
        parent_callback = super().before_import(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        if not property_options_values and not schema_property_value:
            return parent_callback

        def import_property_options(
            instance: CollectionElementSubClass,
            id_mapping: Dict[str, Any],
            import_context: Dict[str, Any],
        ):
            if parent_callback is not None:
                parent_callback(instance, id_mapping, import_context)

            data_source_id = import_context.get("data_source_id")
            service = None
            if data_source_id:
                try:
                    data_source = DataSourceHandler().get_data_source(data_source_id)
                    # A data source without a service type has no schema to map
                    # the property options to, so they are skipped as well.
                    service = (
                        data_source.service.specific if data_source.service else None
                    )
                except DataSourceDoesNotExist:
                    # The element may reference a data source that has since been
                    # trashed; skip the property options rather than crash the import.
                    service = None

            service_type = (
                service_type_registry.get_by_model(service) if service else None
            )

            if service_type:
                # Map the schema_property to the new ID.
                if instance.schema_property:
                    imported_schema_property = service_type.import_property_name(
                        instance.schema_property, id_mapping
                    )
                    if instance.schema_property != imported_schema_property:
                        instance.schema_property = imported_schema_property
                        instance.save(update_fields=["schema_property"])

                # Map property_options schema_property values to new IDs.
                property_options = []
                for po in property_options_values:
                    imported_field_dbname = service_type.import_property_name(
                        po["schema_property"], id_mapping
                    )
                    # Trashed fields won't be included — skip them.
                    if imported_field_dbname is not None:
                        property_options.append(
                            {**po, "schema_property": imported_field_dbname}
                        )

                options = [
                    CollectionElementPropertyOptions(**po, element=instance)
                    for po in property_options
                ]
                CollectionElementPropertyOptions.objects.bulk_create(options)
                instance.property_options.add(*options)

        return import_property_options

    def extract_properties(self, instance: Element, **kwargs) -> Dict[int, List[str]]:
        """
        Some collection elements (e.g. Repeat Element) may have a nested
        collection element which uses a schema_property. This property points
        to a field name that is connected to the parent collection element's
        data source.

        This method is overridden to ensure that any schema_property is also
        included in the list of field names used by the element.
        """

        properties = super().extract_properties(instance, **kwargs)

        # if we have a data_source_id in the context from a parent or from the
        # current instance
        data_source_id = instance.data_source_id or kwargs.get("data_source_id", None)
        data_source = None
        if data_source_id:
            try:
                data_source = DataSourceHandler().get_data_source(
                    data_source_id, with_cache=True
                )
            except DataSourceDoesNotExist:
                # The element may still reference a data source that has since been
                # trashed (soft-deleted): the reference is kept so it can be restored.
                # Treat it as absent so property extraction skips it rather than
                # crashing the (public) property computation.
                data_source = None

        if (schema_property := instance.schema_property) and data_source:
            service = data_source.service.specific
            properties[data_source.service_id] = (
                service.get_type().extract_collection_properties(
                    service, schema_property
                )
            )

        property_options = [
            field_name
            for field_name, options in ElementHandler()
            .get_element_property_options(instance)
            .items()
            if any(options.values())
        ]

        if data_source and property_options:
            properties.setdefault(data_source.service_id, []).extend(property_options)

        # We need the id for the element
        if data_source and data_source.service_id:
            service = data_source.service.specific
            id_property = service.get_type().get_id_property(service)
            if id_property not in properties.setdefault(service.id, []):
                properties[service.id].append(id_property)

        return properties


class CollectionElementWithFieldsTypeMixin(CollectionElementTypeMixin):
    """
    As subclass of `CollectionElementTypeMixin` which extends its functionality to
    include fields. This mixin is used for elements that have fields, like tables.
    """

    @property
    def serializer_field_names(self):
        return super().serializer_field_names + ["fields"]

    @property
    def serializer_field_overrides(self):
        return {
            **super().serializer_field_overrides,
            "fields": CollectionFieldSerializer(many=True, required=False),
        }

    class SerializedDict(CollectionElementTypeMixin.SerializedDict):
        fields: List[Dict]

    def export_prepared_values(
        self,
        instance: CollectionElementSubClass,
        field_names: Optional[Collection[str]] = None,
    ):
        """
        Adds the fields, which are saved by `after_update`, so that undo and redo
        can restore them. The Kuma tools change columns in this shape too.
        """

        values = super().export_prepared_values(instance, field_names)
        if self.exports("fields", field_names):
            values["fields"] = self.get_field_values(instance)
        return values

    def get_uids_removed_by_update(
        self, instance: CollectionElementSubClass, values: Dict[str, Any]
    ) -> Set[str]:
        if "fields" not in values:
            return super().get_uids_removed_by_update(instance, values)
        kept = {str(field.get("uid")) for field in values["fields"]}
        return {str(field.uid) for field in instance.fields.all()} - kept

    def get_event_names(self, instance: CollectionElementSubClass) -> List[str]:
        """
        The events of an element with fields are the events of its collection
        fields, prefixed with the field's uid.
        """

        return [
            f"{field.uid}_{event_name}"
            for field in instance.fields.all()
            for event_name in collection_field_type_registry.get(field.type).event_names
        ]

    def get_field_values(
        self, instance: CollectionElementSubClass
    ) -> List[Dict[str, Any]]:
        """
        Return the element's fields in display order, keyed like the items of the
        ``fields`` value an update takes. An update replaces every field, so sending
        these back keeps each field as it is, with its uid and so its workflow
        actions.

        :param instance: The element. Its fields are read with ``fields.all()``, so
            fetch it fresh when it may have been prefetched before a change.
        :return: One dict of values per field.
        """

        excluded = frozenset({"id", "order"})
        return [get_saved_values(field, excluded) for field in instance.fields.all()]

    def serialize_property(
        self,
        element: CollectionElementSubClass,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        You can customize the behavior of the serialization of a property with this
        hook.
        """

        if prop_name == "fields":
            return [
                collection_field_type_registry.get(f.type).export_serialized(f)
                for f in element.fields.all()
            ]

        return super().serialize_property(
            element,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

    def after_create(self, instance: CollectionElementSubClass, values):
        default_fields = [
            {
                "name": _("Column %(count)s") % {"count": 1},
                "type": "text",
                "config": {"value": ""},
            },
            {
                "name": _("Column %(count)s") % {"count": 2},
                "type": "text",
                "config": {"value": ""},
            },
            {
                "name": _("Column %(count)s") % {"count": 3},
                "type": "text",
                "config": {"value": ""},
            },
        ]

        fields = values.get("fields", default_fields)

        created_fields = CollectionField.objects.bulk_create(
            [
                CollectionField(**field, order=index)
                for index, field in enumerate(fields)
            ]
        )
        instance.fields.add(*created_fields)

    def after_update(
        self, instance: CollectionElementSubClass, values, changes: Dict[str, Tuple]
    ):
        """
        After the element has been updated we need to update the fields.

        :param instance: The instance of the element that has been updated.
        :param values: The values that have been updated.
        :param changes: A dictionary containing all changes which were made to the
            collection element prior to `after_update` being called.
        :return: None
        """

        if "fields" in values:
            # If the collection element contains fields that are being deleted,
            # we also need to delete the associated workflow actions.
            query = Q()
            for field in values["fields"]:
                if "uid" in field:
                    query |= Q(uid=field["uid"])

            # Call before delete hook of removed fields
            for field in instance.fields.exclude(query):
                field.get_type().before_delete(field, instance)

            # Remove previous fields
            instance.fields.all().delete()

            created_fields = CollectionField.objects.bulk_create(
                [
                    CollectionField(**field, order=index)
                    for index, field in enumerate(values["fields"])
                ]
            )
            instance.fields.add(*created_fields)

        super().after_update(instance, values, changes)

    def before_delete(self, instance: CollectionElementSubClass):
        # Call the before_delete hook of all fields
        for field in instance.fields.all():
            field.get_type().before_delete(field, instance)

        instance.fields.all().delete()

    def create_instance_from_serialized(
        self,
        serialized_values: Dict[str, Any],
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """Deals with the fields"""

        fields = serialized_values.pop("fields", [])

        instance = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        # Create fields immediately — they don't need import context.
        created_fields = [
            collection_field_type_registry.get(f["type"]).import_serialized(
                f, id_mapping, **kwargs
            )
            for f in fields
        ]

        for i, f in enumerate(created_fields):
            f.order = i

        CollectionField.objects.bulk_create(created_fields)
        instance.fields.add(*created_fields)

        return instance

    def import_formulas(
        self,
        instance,
        id_mapping: Dict[str, Any],
        import_formula,
        **import_context,
    ):
        updated_models = super().import_formulas(
            instance,
            id_mapping,
            import_formula,
            **import_context,
        )

        for collection_field in instance.fields.all():
            updated_models |= collection_field.get_type().import_formulas(
                collection_field,
                id_mapping,
                import_formula,
                **import_context,
            )
            updated_models.add(collection_field)

        return updated_models

    def extract_properties(
        self,
        instance: CollectionElementSubClass,
        **kwargs,
    ) -> Dict[int, List[str]]:
        """
        Extract all formula field names of the collection element instance.

        Returns a dict where keys are the Service ID and values are a list of
        field names, e.g.: {164: ['field_5440', 'field_5441', 'field_5439']}
        """

        # First get from the current element
        result = super().extract_properties(instance, **kwargs)

        # then extract the properties used in the collection field formulas
        formula_context = kwargs | self.import_context_addition(instance)

        for collection_field in instance.fields.all():
            result = merge_dicts_no_duplicates(
                result,
                collection_field.get_type().extract_properties(
                    collection_field, **formula_context
                ),
            )

        return result


class FormElementTypeMixin:
    def is_valid(
        self,
        element: Type[FormElement],
        value: Any,
        dispatch_context: DispatchContext,
    ) -> Any:
        """
        Given an element and form data value, returns whether it's valid.
        Used by `FormDataProviderType` to determine if form data is valid.

        :param element: The element we're trying to use form data in.
        :param value: The form data value, which may be invalid.
        :param dispatch_context: The dispatch context of the request.
        :return: Whether the value is valid or not for this element.
        """

        if element.required and not value:
            raise ValueError("The value is required")

        return value


class MultiPageElementTypeMixin:
    is_multi_page_element = True

    def validate_position(
        self,
        page,
        reference_element,
        place_in_container: str,
        position: GraphPointPositionType = None,
    ):
        parent_element = (
            reference_element
            if position == GraphPointPosition.CHILD
            else reference_element.get_parent_point()
            if reference_element is not None
            else None
        )

        if parent_element is not None:
            raise DRFValidationError(
                "This element type can't be added as child of another element."
            )

        if not page.shared:
            raise DRFValidationError(
                "This element type can't be added as root of an unshared page."
            )

        return None

    @property
    def serializer_field_names(self):
        return super().serializer_field_names + [
            "behaviour",
            "share_type",
            "pages",
        ]

    @property
    def allowed_fields(self):
        return super().allowed_fields + [
            "behaviour",
            "share_type",
        ]

    class SerializedDict(ElementDict):
        behaviour: str
        share_type: str
        pages: List[int]

    def after_create(self, instance, values):
        """
        Add the pages
        """

        from baserow.contrib.builder.pages.models import Page

        super().after_create(instance, values)

        if "pages" in values:
            pages = PageHandler().get_pages(
                instance.page.builder,
                base_queryset=Page.objects_without_shared.filter(
                    id__in=[p.id for p in values["pages"]]
                ),
            )
            instance.pages.add(*pages)

    def after_update(self, instance: Any, values: Dict, changes: Dict[str, Tuple]):
        """
        Updates the pages.
        """

        from baserow.contrib.builder.pages.models import Page

        super().after_update(instance, values, changes)

        if "pages" in values:
            pages = PageHandler().get_pages(
                instance.page.builder,
                base_queryset=Page.objects_without_shared.filter(
                    id__in=[p.id for p in values["pages"]]
                ),
            )
            instance.pages.clear()
            instance.pages.add(*pages)

    def serialize_property(
        self,
        element: "MultiPageElementTypeMixin",
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """
        You can customize the behavior of the serialization of a property with this
        hook.
        """

        if prop_name == "pages":
            return [page.id for page in element.pages.all()]

        return super().serialize_property(
            element,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

    def create_instance_from_serialized(
        self,
        serialized_values: Dict[str, Any],
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        """Deals with the fields"""

        pages = serialized_values.pop("pages", [])

        instance = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )

        pages = [id_mapping["builder_pages"][page_id] for page_id in pages]

        if pages:
            instance.pages.add(*pages)

        return instance

    def get_pytest_params(self, pytest_data_fixture) -> Dict[str, Any]:
        return {"behaviour": "fixed", "share_type": "all"}
