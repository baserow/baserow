from django.db.models import prefetch_related_objects
from django.db.models.manager import BaseManager

from rest_framework import serializers

from baserow.contrib.integrations.local_baserow.models import (
    LocalBaserowTableServiceFilter,
    LocalBaserowTableServiceFilterGroup,
    LocalBaserowTableServiceSort,
)
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.services.models import (
    SERVICE_FILTER_TYPE_AND,
    SERVICE_FILTER_TYPES,
)
from baserow.core.services.serializers import SampleEventSerializer


class LocalBaserowTableServiceSortSerializer(serializers.ModelSerializer):
    order = serializers.IntegerField(read_only=True)
    trashed = serializers.BooleanField(
        source="field.trashed",
        read_only=True,
        help_text="A sort is considered trashed if "
        "the field it's associated with is trashed.",
    )

    class Meta:
        model = LocalBaserowTableServiceSort
        fields = ("id", "field", "order", "trashed", "order_by")
        extra_kwargs = {
            "field": {
                "help_text": "The ID of the field to sort on, one of the fields of "
                "the service's table."
            }
        }


class LocalBaserowTableServiceSortSerializerMixin(serializers.Serializer):
    """
    A serializer mixin for services which implement the local Baserow sortable mixin.
    It ensures that when serialize the service, *all* sortings (including those pointing
    to trashed fields) are serialized.
    """

    rows_outside_fields = {
        "sortings": LocalBaserowTableServiceSortSerializer(
            many=True,
            required=False,
            help_text="The fields to sort the rows on, the most important first. The "
            "list you send replaces the saved one.",
        )
    }

    def to_representation(self, instance):
        if isinstance(instance, dict):
            return instance

        representation = super().to_representation(instance)
        representation["sortings"] = LocalBaserowTableServiceSortSerializer(
            instance.service_sorts.all(),
            context=self.context,
            many=True,
        ).data
        return representation

    def to_internal_value(self, data):
        sortings = data.pop("sortings", None)
        data = super().to_internal_value(data)
        if sortings is not None:
            data["service_sorts"] = [
                LocalBaserowTableServiceSortSerializer(
                    context=self.context
                ).to_internal_value(ss)
                for ss in sortings
            ]
        return data


class LocalBaserowTableServiceFilterGroupSerializer(serializers.ModelSerializer):
    id = serializers.CharField(
        help_text="A unique identifier for the filter group. On read this is the "
        "group's id; on write it may be a client-generated id used to link filters "
        "and nested groups to this group within the request payload."
    )
    parent_group = serializers.CharField(
        source="parent_group_id",
        required=False,
        allow_null=True,
        default=None,
        help_text="The id of the parent filter group, or null for a group directly "
        "under the service.",
    )
    filter_type = serializers.ChoiceField(
        choices=SERVICE_FILTER_TYPES,
        required=False,
        default=SERVICE_FILTER_TYPE_AND,
        help_text="Indicates whether all the filters in the group should match (AND) "
        "or any of them (OR). Defaults to AND when omitted from the payload.",
    )

    class Meta:
        model = LocalBaserowTableServiceFilterGroup
        fields = ("id", "filter_type", "parent_group")


class LocalBaserowTableServiceFilterSerializer(serializers.ModelSerializer):
    value = FormulaSerializerField(
        help_text="A formula for the filter's value, which `type` reads as text, a "
        "number, the ID of a select option, `1` or `0` for a boolean, or "
        "`{timezone}?{value}?{operator}` for a date, like "
        "`Europe/Rome?2024-05-01?exact_date` or `UTC??today`.",
    )
    trashed = serializers.BooleanField(
        source="field.trashed",
        read_only=True,
        help_text="A filter is considered trashed if "
        "the field it's associated with is trashed.",
    )
    group = serializers.CharField(
        source="group_id",
        required=False,
        allow_null=True,
        default=None,
        help_text="The id of the filter group this filter belongs to, or null if it "
        "applies directly to the service.",
    )
    order = serializers.IntegerField(read_only=True)

    class Meta:
        model = LocalBaserowTableServiceFilter
        fields = (
            "id",
            "order",
            "field",
            "type",
            "value",
            "trashed",
            "group",
        )
        extra_kwargs = {
            "field": {
                "help_text": "The ID of the field to filter on, one of the fields of "
                "the service's table."
            },
            "type": {
                "help_text": "How the field's value is compared to `value`: the type "
                "of a view filter that is compatible with the field, such as `equal`, "
                "`contains` or `single_select_equal`."
            },
        }


class LocalBaserowTableServiceFilterSerializerMixin(serializers.Serializer):
    """
    A serializer mixin for services which implement the local Baserow filterable mixin.
    It ensures that when serialize the service, *all* filters (including those pointing
    to trashed fields) are serialized.
    """

    rows_outside_fields = {
        "filters": LocalBaserowTableServiceFilterSerializer(
            many=True,
            required=False,
            help_text="The conditions a row must meet to be used. The list you send "
            "replaces the saved one.",
        ),
        "filter_groups": LocalBaserowTableServiceFilterGroupSerializer(
            many=True,
            required=False,
            help_text="Groups that filters can be put in, to combine AND and OR. The "
            "list you send replaces the saved one, and a group you leave out is "
            "deleted with its filters.",
        ),
    }

    def to_representation(self, instance):
        if isinstance(instance, dict):
            return instance

        representation = super().to_representation(instance)
        representation["filters"] = LocalBaserowTableServiceFilterSerializer(
            instance.service_filters.all(),
            many=True,
            context=self.context,
        ).data
        representation["filter_groups"] = LocalBaserowTableServiceFilterGroupSerializer(
            instance.service_filter_groups.all(),
            many=True,
            context=self.context,
        ).data
        return representation

    def to_internal_value(self, data):
        filters = data.pop("filters", None)
        filter_groups = data.pop("filter_groups", None)
        data = super().to_internal_value(data)
        if filters is not None:
            data["service_filters"] = [
                LocalBaserowTableServiceFilterSerializer(
                    context=self.context
                ).to_internal_value(sf)
                for sf in filters
            ]
        if filter_groups is not None:
            data["service_filter_groups"] = [
                LocalBaserowTableServiceFilterGroupSerializer(
                    context=self.context
                ).to_internal_value(fg)
                for fg in filter_groups
            ]
        return data


class LocalBaserowTableServiceFieldMappingListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        # `trashed` reads each mapping's field. A service fetched through
        # `enhance_queryset` has them already, any other loads them all at once
        # here rather than one query per mapping.
        if isinstance(data, BaseManager):
            data = list(data.all())
            prefetch_related_objects(data, "field")
        return super().to_representation(data)


class LocalBaserowTableServiceFieldMappingSerializer(serializers.Serializer):
    field_id = serializers.IntegerField(
        help_text="The ID of the field to write, one of the fields of the table."
    )
    enabled = serializers.BooleanField(
        help_text="Whether the value is written. A mapping set to false is ignored."
    )
    value = FormulaSerializerField(
        help_text="The value to write, as the field's type takes it: text, a number, "
        "`true` or `false`, a date like `2024-05-01`, a select option or linked row by "
        "its name, or a collaborator by their user ID. A date with a time is read as "
        "UTC, whatever timezone the field shows, unless it ends with an offset, like "
        "`2024-05-01 10:30+02:00`. Write a duration like `1h 30m`: a plain number "
        "counts as seconds, and what `1:30` means depends on the field's format. "
        "Separate several linked rows, options or collaborators with commas, and put "
        "a name that has a comma in it in double quotes. A single select takes one "
        "name, written as it is and never in quotes."
    )
    trashed = serializers.BooleanField(
        source="field.trashed",
        read_only=True,
        help_text="A field mapping is considered trashed if the field it's "
        "associated with is trashed.",
    )

    class Meta:
        list_serializer_class = LocalBaserowTableServiceFieldMappingListSerializer


class LocalBaserowRowsSampleEventSerializer(SampleEventSerializer):
    row_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        max_length=200,
        required=False,
        help_text="The rows of the event. The table's newest row when empty.",
    )
