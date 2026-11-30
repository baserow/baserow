from django.apps import AppConfig


class DashboardConfig(AppConfig):
    name = "baserow.contrib.dashboard"

    def ready(self):
        from baserow.core.action.registries import action_type_registry
        from baserow.core.registries import (
            application_type_registry,
            object_scope_type_registry,
            operation_type_registry,
        )
        from baserow.core.trash.registries import trash_item_type_registry
        from baserow.ws.registries import page_registry

        from .application_types import DashboardApplicationType

        application_type_registry.register(DashboardApplicationType())

        from .data_providers import (
            WidgetDataProviderType,
            dashboard_data_provider_type_registry,
        )

        dashboard_data_provider_type_registry.register(WidgetDataProviderType())

        from baserow.contrib.dashboard.object_scopes import DashboardObjectScopeType

        object_scope_type_registry.register(DashboardObjectScopeType())

        from baserow.contrib.dashboard.last_viewed_types import (
            DashboardLastViewedItemType,
        )
        from baserow.core.registries import last_viewed_item_type_registry

        last_viewed_item_type_registry.register(DashboardLastViewedItemType())

        from baserow.contrib.dashboard.data_sources.object_scopes import (
            DashboardDataSourceObjectScopeType,
        )

        object_scope_type_registry.register(DashboardDataSourceObjectScopeType())

        from baserow.contrib.dashboard.widgets.object_scopes import (
            WidgetObjectScopeType,
        )

        object_scope_type_registry.register(WidgetObjectScopeType())

        from baserow.contrib.dashboard.widgets.operations import (
            CreateWidgetOperationType,
            DeleteWidgetOperationType,
            ListWidgetsOperationType,
            ReadWidgetOperationType,
            RestoreWidgetOperationType,
            UpdateWidgetLayoutOperationType,
            UpdateWidgetOperationType,
        )

        operation_type_registry.register(ListWidgetsOperationType())
        operation_type_registry.register(ReadWidgetOperationType())
        operation_type_registry.register(CreateWidgetOperationType())
        operation_type_registry.register(UpdateWidgetOperationType())
        operation_type_registry.register(UpdateWidgetLayoutOperationType())
        operation_type_registry.register(DeleteWidgetOperationType())
        operation_type_registry.register(RestoreWidgetOperationType())

        from baserow.contrib.dashboard.data_sources.operations import (
            CreateDashboardDataSourceOperationType,
            DeleteDashboardDataSourceOperationType,
            DispatchDashboardDataSourceOperationType,
            ListDashboardDataSourcesOperationType,
            ReadDashboardDataSourceOperationType,
            UpdateDashboardDataSourceOperationType,
        )

        operation_type_registry.register(ListDashboardDataSourcesOperationType())
        operation_type_registry.register(CreateDashboardDataSourceOperationType())
        operation_type_registry.register(DeleteDashboardDataSourceOperationType())
        operation_type_registry.register(UpdateDashboardDataSourceOperationType())
        operation_type_registry.register(ReadDashboardDataSourceOperationType())
        operation_type_registry.register(DispatchDashboardDataSourceOperationType())

        from baserow.contrib.dashboard.operations import (
            UpdateDashboardSlugOperationType,
        )

        operation_type_registry.register(UpdateDashboardSlugOperationType())

        from baserow.contrib.dashboard.widgets.registries import widget_type_registry
        from baserow.contrib.dashboard.widgets.widget_types import (
            DateFilterWidgetType,
            SummaryWidgetType,
            TextFilterWidgetType,
        )

        widget_type_registry.register(SummaryWidgetType())
        widget_type_registry.register(TextFilterWidgetType())
        widget_type_registry.register(DateFilterWidgetType())

        from baserow.contrib.dashboard.widgets.trash_types import (
            WidgetTrashableItemType,
        )

        trash_item_type_registry.register(WidgetTrashableItemType())

        from .ws.pages import DashboardPageType

        page_registry.register(DashboardPageType())

        from baserow.core.abuse_reports.registries import (
            abuse_report_resource_type_registry,
        )

        from .abuse_reports import DashboardAbuseReportResourceType

        abuse_report_resource_type_registry.register(DashboardAbuseReportResourceType())

        from baserow.core.registries import permission_manager_type_registry

        from .permission_manager import AllowIfTemplatePermissionManagerType

        prev_manager = permission_manager_type_registry.get(
            AllowIfTemplatePermissionManagerType.type
        )
        permission_manager_type_registry.unregister(
            AllowIfTemplatePermissionManagerType.type
        )
        permission_manager_type_registry.register(
            AllowIfTemplatePermissionManagerType(prev_manager)
        )

        import baserow.contrib.dashboard.receivers  # noqa: F401
        from baserow.contrib.dashboard.actions import (
            RotateDashboardSlugActionType,
            UpdateDashboardSharingActionType,
        )
        from baserow.contrib.dashboard.data_sources.actions import (
            UpdateDashboardDataSourceActionType,
        )
        from baserow.contrib.dashboard.widgets.actions import (
            CreateWidgetActionType,
            DeleteWidgetActionType,
            UpdateWidgetActionType,
            UpdateWidgetLayoutActionType,
        )

        from .ws.receivers import (  # noqa: F401
            dashboard_data_source_updated,
            widget_created,
            widget_deleted,
            widget_updated,
            widgets_layout_updated,
        )

        action_type_registry.register(CreateWidgetActionType())
        action_type_registry.register(UpdateWidgetActionType())
        action_type_registry.register(UpdateWidgetLayoutActionType())
        action_type_registry.register(DeleteWidgetActionType())
        action_type_registry.register(UpdateDashboardDataSourceActionType())
        action_type_registry.register(RotateDashboardSlugActionType())
        action_type_registry.register(UpdateDashboardSharingActionType())

        from baserow.core.search.registries import workspace_search_registry

        from .search_types import DashboardSearchType

        workspace_search_registry.register(DashboardSearchType())

        from baserow.contrib.dashboard.mcp.dashboards.tools import (
            CreateDashboardMcpTool,
            ListDashboardsMcpTool,
            UpdateDashboardMcpTool,
        )
        from baserow.contrib.dashboard.mcp.widgets.tools import (
            CreateWidgetsMcpTool,
            DeleteWidgetsMcpTool,
            GetWidgetDataMcpTool,
            ListWidgetsMcpTool,
            UpdateWidgetsMcpTool,
        )
        from baserow.contrib.dashboard.tools.registries import (
            widget_tool_type_registry,
        )
        from baserow.contrib.dashboard.tools.widget_tool_types import (
            SummaryWidgetToolType,
        )
        from baserow.core.mcp.groups import (
            DashboardDeleteMCPToolGroup,
            DashboardEditMCPToolGroup,
            DashboardReadMCPToolGroup,
            mcp_tool_group_registry,
        )
        from baserow.core.mcp.registries import mcp_tool_registry

        widget_tool_type_registry.register(SummaryWidgetToolType())

        mcp_tool_group_registry.register(DashboardReadMCPToolGroup())
        mcp_tool_group_registry.register(DashboardEditMCPToolGroup())
        mcp_tool_group_registry.register(DashboardDeleteMCPToolGroup())
        mcp_tool_registry.register(ListDashboardsMcpTool())
        mcp_tool_registry.register(ListWidgetsMcpTool())
        mcp_tool_registry.register(GetWidgetDataMcpTool())
        mcp_tool_registry.register(CreateDashboardMcpTool())
        mcp_tool_registry.register(UpdateDashboardMcpTool())
        mcp_tool_registry.register(CreateWidgetsMcpTool())
        mcp_tool_registry.register(UpdateWidgetsMcpTool())
        mcp_tool_registry.register(DeleteWidgetsMcpTool())
        from baserow.contrib.dashboard.data_sources.service_filter_target_types import (
            DashboardDataSourceServiceFilterTargetType,
        )
        from baserow.contrib.integrations.local_baserow.service_filters.registries import (
            service_filter_target_type_registry,
        )

        service_filter_target_type_registry.register(
            DashboardDataSourceServiceFilterTargetType()
        )
