from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.services.serializers import ServiceSerializer, UpdateServiceSerializer
from baserow.contrib.dashboard.data_sources.models import DashboardDataSource
from baserow.core.datetime import parse_timezone


class DashboardDataSourceSerializer(ServiceSerializer):
    """
    Basic data source serializer mostly for returned values.
    This serializer flatten the service properties so that from
    an API POV only the data source object exists.
    """

    id = serializers.SerializerMethodField(help_text="Data source id.")
    name = serializers.SerializerMethodField(
        help_text=DashboardDataSource._meta.get_field("name").help_text
    )
    dashboard_id = serializers.SerializerMethodField(
        help_text=DashboardDataSource._meta.get_field("dashboard").help_text
    )
    order = serializers.SerializerMethodField(
        help_text=DashboardDataSource._meta.get_field("order").help_text
    )
    type = serializers.SerializerMethodField(help_text="The type of the data source.")

    def _get_service_instance(self, instance):
        # We generate the service schema using a `Service` instance.
        # If the `instance` is a `DashboardDataSource` instance, traverse its
        # 1-1 relation to `Service` and serialize it.
        return (
            instance.service if isinstance(instance, DashboardDataSource) else instance
        )

    @extend_schema_field(OpenApiTypes.STR)
    def get_type(self, instance):
        service_instance = self._get_service_instance(instance)
        if service_instance:
            return super().get_type(service_instance)
        else:
            return None

    @extend_schema_field(OpenApiTypes.INT)
    def get_id(self, instance):
        return self.context["data_source"].id

    @extend_schema_field(OpenApiTypes.STR)
    def get_name(self, instance):
        return self.context["data_source"].name

    @extend_schema_field(OpenApiTypes.INT)
    def get_dashboard_id(self, instance):
        return self.context["data_source"].dashboard_id

    @extend_schema_field(OpenApiTypes.STR)
    def get_order(self, instance):
        return str(self.context["data_source"].order)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_schema(self, instance):
        service_instance = self._get_service_instance(instance)
        if service_instance:
            return super().get_schema(service_instance)
        return None

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_context_data(self, instance):
        service_instance = self._get_service_instance(instance)
        if service_instance:
            return super().get_context_data(service_instance)
        else:
            return {}

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_context_data_schema(self, instance):
        service_instance = self._get_service_instance(instance)
        if service_instance:
            return super().get_context_data_schema(service_instance)
        else:
            return None

    class Meta(ServiceSerializer.Meta):
        fields = ServiceSerializer.Meta.fields + (
            "name",
            "dashboard_id",
            "order",
        )
        extra_kwargs = {
            **ServiceSerializer.Meta.extra_kwargs,
            "name": {"read_only": True},
            "dashboard_id": {"read_only": True},
            "order": {"read_only": True, "help_text": "Lowest first."},
        }


class UpdateDashboardDataSourceSerializer(UpdateServiceSerializer):
    name = serializers.CharField(required=False)
    link_filter_widget_id = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        help_text=(
            "A filter widget that links this widget once it shows a table, with "
            "the conditions of the first widget it filters on that table."
        ),
    )

    class Meta(ServiceSerializer.Meta):
        fields = UpdateServiceSerializer.Meta.fields + (
            "name",
            "link_filter_widget_id",
        )


class DashboardDispatchSerializer(serializers.Serializer):
    timezone = serializers.CharField(
        required=False,
        help_text="The viewer's IANA timezone or fixed UTC offset (±HH:MM).",
    )
    widget_data = serializers.DictField(
        required=False,
        default=dict,
        help_text=(
            "Viewer selections keyed by widget ID. A Date filter accepts an ISO date "
            "or, in range mode, an object with inclusive start and end dates, e.g. "
            '{"start": "2026-11-29", "end": "2026-12-01"}. '
            "Send an empty string to clear a Date filter or omit its key to use its default."
        ),
    )

    def validate_timezone(self, value):
        try:
            parse_timezone(value)
        except ValueError as exc:
            raise serializers.ValidationError(
                "Expected an IANA timezone or a UTC offset such as +05:45.",
                code="invalid_choice",
            ) from exc
        return value
