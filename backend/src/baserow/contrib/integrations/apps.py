from django.apps import AppConfig


class IntegrationsConfig(AppConfig):
    name = "baserow.contrib.integrations"

    def ready(self):
        from baserow.contrib.integrations.ai.integration_types import AIIntegrationType
        from baserow.contrib.integrations.core.integration_types import (
            HTTPAuthIntegrationType,
            SMTPIntegrationType,
        )
        from baserow.contrib.integrations.google.integration_types import (
            GoogleIntegrationType,
        )
        from baserow.contrib.integrations.google.service_types import (
            GoogleGmailSendEmailServiceType,
        )
        from baserow.contrib.integrations.local_baserow.integration_types import (
            LocalBaserowIntegrationType,
        )
        from baserow.contrib.integrations.mcp.integration_types import (
            MCPServerIntegrationType,
        )
        from baserow.contrib.integrations.microsoft.integration_types import (
            MicrosoftIntegrationType,
        )
        from baserow.contrib.integrations.slack.integration_types import (
            SlackBotIntegrationType,
        )
        from baserow.core.integrations.registries import integration_type_registry
        from baserow.core.services.registries import service_type_registry

        integration_type_registry.register(GoogleIntegrationType())
        service_type_registry.register(GoogleGmailSendEmailServiceType())
        from baserow.contrib.integrations.google.sheets_service_types import (
            GoogleSheetsAppendRowsServiceType,
            GoogleSheetsBatchUpdateValuesServiceType,
            GoogleSheetsClearRangeServiceType,
            GoogleSheetsCreateSpreadsheetServiceType,
            GoogleSheetsCreateWorksheetServiceType,
            GoogleSheetsDeleteRowsServiceType,
            GoogleSheetsDeleteWorksheetServiceType,
            GoogleSheetsFindRowsServiceType,
            GoogleSheetsGetSpreadsheetServiceType,
            GoogleSheetsInsertRowsServiceType,
            GoogleSheetsListRowsServiceType,
            GoogleSheetsListWorksheetsServiceType,
            GoogleSheetsReadRangeServiceType,
            GoogleSheetsRenameWorksheetServiceType,
            GoogleSheetsUpdateRangeServiceType,
        )

        service_type_registry.register(GoogleSheetsCreateSpreadsheetServiceType())
        service_type_registry.register(GoogleSheetsGetSpreadsheetServiceType())
        service_type_registry.register(GoogleSheetsListWorksheetsServiceType())
        service_type_registry.register(GoogleSheetsCreateWorksheetServiceType())
        service_type_registry.register(GoogleSheetsRenameWorksheetServiceType())
        service_type_registry.register(GoogleSheetsDeleteWorksheetServiceType())
        service_type_registry.register(GoogleSheetsReadRangeServiceType())
        service_type_registry.register(GoogleSheetsListRowsServiceType())
        service_type_registry.register(GoogleSheetsFindRowsServiceType())
        service_type_registry.register(GoogleSheetsAppendRowsServiceType())
        service_type_registry.register(GoogleSheetsUpdateRangeServiceType())
        service_type_registry.register(GoogleSheetsBatchUpdateValuesServiceType())
        service_type_registry.register(GoogleSheetsClearRangeServiceType())
        service_type_registry.register(GoogleSheetsInsertRowsServiceType())
        service_type_registry.register(GoogleSheetsDeleteRowsServiceType())

        integration_type_registry.register(LocalBaserowIntegrationType())
        integration_type_registry.register(SMTPIntegrationType())
        integration_type_registry.register(HTTPAuthIntegrationType())
        integration_type_registry.register(AIIntegrationType())
        integration_type_registry.register(SlackBotIntegrationType())
        integration_type_registry.register(MCPServerIntegrationType())
        integration_type_registry.register(MicrosoftIntegrationType())

        from baserow.contrib.integrations.mcp.actions import (
            ConnectMCPServerAccountActionType,
            DisconnectMCPServerAccountActionType,
            UpdateMCPServerToolsActionType,
        )
        from baserow.core.action.registries import action_type_registry

        action_type_registry.register(UpdateMCPServerToolsActionType())
        action_type_registry.register(ConnectMCPServerAccountActionType())
        action_type_registry.register(DisconnectMCPServerAccountActionType())

        from baserow.contrib.integrations.oauth_account.actions import (
            ConnectOAuthAccountActionType,
            DisconnectOAuthAccountActionType,
        )

        action_type_registry.register(ConnectOAuthAccountActionType())
        action_type_registry.register(DisconnectOAuthAccountActionType())

        from baserow.contrib.integrations.plugins import IntegrationsPlugin
        from baserow.core.registries import plugin_registry

        plugin_registry.register(IntegrationsPlugin())

        from baserow.contrib.integrations.ai.ai_provider_feature_types import (
            AIAgentAIProviderModelFeatureType,
        )
        from baserow.core.ai_provider.registries import (
            ai_provider_model_feature_type_registry,
        )

        ai_provider_model_feature_type_registry.register(
            AIAgentAIProviderModelFeatureType()
        )

        from baserow.contrib.integrations.local_baserow.service_types import (
            LocalBaserowAggregateRowsUserServiceType,
            LocalBaserowCreateRowsServiceType,
            LocalBaserowDeleteRowServiceType,
            LocalBaserowFieldsUpdatedTriggerServiceType,
            LocalBaserowGetRowUserServiceType,
            LocalBaserowListRowsUserServiceType,
            LocalBaserowRowsCreatedTriggerServiceType,
            LocalBaserowRowsDeletedTriggerServiceType,
            LocalBaserowRowsUpdatedTriggerServiceType,
            LocalBaserowUpdateRowsServiceType,
            LocalBaserowUpsertRowServiceType,
        )

        service_type_registry.register(LocalBaserowGetRowUserServiceType())
        service_type_registry.register(LocalBaserowListRowsUserServiceType())
        service_type_registry.register(LocalBaserowAggregateRowsUserServiceType())
        service_type_registry.register(LocalBaserowUpsertRowServiceType())
        service_type_registry.register(LocalBaserowCreateRowsServiceType())
        service_type_registry.register(LocalBaserowUpdateRowsServiceType())
        service_type_registry.register(LocalBaserowDeleteRowServiceType())
        service_type_registry.register(LocalBaserowRowsCreatedTriggerServiceType())
        service_type_registry.register(LocalBaserowRowsUpdatedTriggerServiceType())
        service_type_registry.register(LocalBaserowRowsDeletedTriggerServiceType())
        service_type_registry.register(LocalBaserowFieldsUpdatedTriggerServiceType())

        from baserow.contrib.integrations.slack.service_types import (
            SlackWriteMessageServiceType,
        )

        service_type_registry.register(SlackWriteMessageServiceType())

        from baserow.contrib.integrations.core.service_types import (
            CoreCSVFileReaderServiceType,
            CoreGotoServiceType,
            CoreHTTPDataSourceServiceType,
            CoreHTTPRequestServiceType,
            CoreHTTPTriggerServiceType,
            CoreInboundEmailTriggerServiceType,
            CoreIteratorServiceType,
            CoreManualTriggerServiceType,
            CorePeriodicTriggerServiceType,
            CoreResponseServiceType,
            CoreRouterServiceType,
            CoreSMTPEmailServiceType,
            CoreStartWorkflowServiceType,
            CoreWaitServiceType,
        )

        service_type_registry.register(CoreHTTPRequestServiceType())
        service_type_registry.register(CoreHTTPDataSourceServiceType())
        service_type_registry.register(CoreSMTPEmailServiceType())
        service_type_registry.register(CoreRouterServiceType())
        service_type_registry.register(CoreGotoServiceType())
        service_type_registry.register(CoreWaitServiceType())
        service_type_registry.register(CoreHTTPTriggerServiceType())
        service_type_registry.register(CoreInboundEmailTriggerServiceType())
        service_type_registry.register(CoreManualTriggerServiceType())
        service_type_registry.register(CoreIteratorServiceType())
        service_type_registry.register(CorePeriodicTriggerServiceType())
        service_type_registry.register(CoreCSVFileReaderServiceType())
        service_type_registry.register(CoreStartWorkflowServiceType())
        service_type_registry.register(CoreResponseServiceType())

        from baserow.contrib.integrations.ai.service_types import AIAgentServiceType

        service_type_registry.register(AIAgentServiceType())

        from baserow.api.settings.registries import settings_data_registry
        from baserow.contrib.integrations.core.settings_data_types import (
            InstanceSMTPSettingsDataType,
        )

        settings_data_registry.register(InstanceSMTPSettingsDataType())

        from baserow.contrib.integrations.local_baserow.mcp.service_filters import (
            ListFilterableDataSourcesMcpTool,
            ListServiceFiltersMcpTool,
            UpdateServiceFiltersMcpTool,
        )
        from baserow.core.mcp.groups import (
            DataSourcesEditMCPToolGroup,
            DataSourcesReadMCPToolGroup,
            mcp_tool_group_registry,
        )
        from baserow.core.mcp.registries import mcp_tool_registry

        mcp_tool_group_registry.register(DataSourcesReadMCPToolGroup())
        mcp_tool_group_registry.register(DataSourcesEditMCPToolGroup())
        mcp_tool_registry.register(ListFilterableDataSourcesMcpTool())
        mcp_tool_registry.register(ListServiceFiltersMcpTool())
        mcp_tool_registry.register(UpdateServiceFiltersMcpTool())

        import baserow.contrib.integrations.signals  # noqa: F403, F401
