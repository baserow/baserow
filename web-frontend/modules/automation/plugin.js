import { defineNuxtPlugin } from '#app'
import {
  GeneralAutomationSettingsType,
  IntegrationsAutomationSettingsType,
} from '@baserow/modules/automation/automationSettingTypes'

import { AutomationApplicationType } from '@baserow/modules/automation/applicationTypes'
import { AutomationWorkflowLastViewedItemType } from '@baserow/modules/automation/lastViewedItemTypes'
import automationApplicationStore from '@baserow/modules/automation/store/automationApplication'
import automationWorkflowStore from '@baserow/modules/automation/store/automationWorkflow'
import automationWorkflowNodeStore from '@baserow/modules/automation/store/automationWorkflowNode'
import automationHistoryStore from '@baserow/modules/automation/store/automationHistory'
import {
  GoogleGmailSendEmailActionNodeType,
  GoogleDriveListFilesActionNodeType,
  GoogleDriveGetFileActionNodeType,
  GoogleDriveDownloadFileActionNodeType,
  GoogleDriveExportFileActionNodeType,
  GoogleDriveUploadFileActionNodeType,
  GoogleDriveCopyFileActionNodeType,
  GoogleDriveCreateFolderActionNodeType,
  GoogleDriveNewFileTriggerNodeType,
  GoogleDriveUpdatedFileTriggerNodeType,
  GoogleDocsCreateDocumentActionNodeType,
  GoogleDocsDocumentUpdatedTriggerNodeType,
  GoogleDocsDocumentCreatedTriggerNodeType,
  GoogleDocsReadDocumentActionNodeType,
  GoogleDocsAppendTextActionNodeType,
  GoogleDocsReplaceTextActionNodeType,
  GoogleDocsCreateFromTemplateActionNodeType,
  LocalBaserowCreateRowActionNodeType,
  LocalBaserowCreateRowsActionNodeType,
  LocalBaserowUpdateRowActionNodeType,
  LocalBaserowUpdateRowsActionNodeType,
  LocalBaserowDeleteRowActionNodeType,
  LocalBaserowGetRowActionNodeType,
  LocalBaserowListRowsActionNodeType,
  LocalBaserowRowsCreatedTriggerNodeType,
  LocalBaserowRowsUpdatedTriggerNodeType,
  LocalBaserowRowsDeletedTriggerNodeType,
  LocalBaserowFieldsUpdatedTriggerNodeType,
  CoreHTTPTriggerNodeType,
  CoreInboundEmailTriggerNodeType,
  LocalBaserowAggregateRowsActionNodeType,
  CoreCSVFileReaderActionNodeType,
  CoreHTTPRequestActionNodeType,
  CoreIteratorActionNodeType,
  CoreSMTPEmailActionNodeType,
  CoreRouterActionNodeType,
  CoreGotoActionNodeType,
  CoreWaitActionNodeType,
  CorePeriodicTriggerNodeType,
  CoreResponseActionNodeType,
  CoreStartWorkflowActionNodeType,
  CoreManualTriggerNodeType,
  AIAgentActionNodeType,
  SlackWriteMessageActionNodeType,
} from '@baserow/modules/automation/nodeTypes'
import {
  ForLoopNodeRecipeType,
  WhileLoopNodeRecipeType,
} from '@baserow/modules/automation/nodeRecipeTypes'
import {
  DuplicateAutomationWorkflowJobType,
  PublishAutomationWorkflowJobType,
} from '@baserow/modules/automation/jobTypes'
import { WorkflowDisabledNotificationType } from '@baserow/modules/automation/notificationTypes.jsx'
import {
  HistoryEditorSidePanelType,
  NodeEditorSidePanelType,
} from '@baserow/modules/automation/editorSidePanelTypes'
import { AutomationSearchType } from '@baserow/modules/automation/searchTypes'
import { searchTypeRegistry } from '@baserow/modules/core/search/types/registry'
import { AutomationGuidedTourType } from '@baserow/modules/automation/guidedTourTypes'
import {
  PreviousNodeDataProviderType,
  CurrentIterationDataProviderType,
  CurrentNodeDataProviderType,
} from '@baserow/modules/automation/dataProviderTypes'

export default defineNuxtPlugin({
  name: 'automation',
  dependsOn: ['core', 'store'],
  setup(nuxtApp) {
    const { $registry, $store } = nuxtApp

    const context = { app: nuxtApp }

    // Register stores
    $store.registerModuleNuxtSafe(
      'automationApplication',
      automationApplicationStore
    )
    $store.registerModuleNuxtSafe('automationWorkflow', automationWorkflowStore)
    $store.registerModuleNuxtSafe(
      'automationWorkflowNode',
      automationWorkflowNodeStore
    )
    $store.registerModuleNuxtSafe('automationHistory', automationHistoryStore)
    $store.registerModuleNuxtSafe(
      'template/automationApplication',
      automationApplicationStore
    )

    $registry.registerNamespace('automationDataProvider')
    $registry.registerNamespace('node')
    $registry.registerNamespace('automationNodeRecipe')
    $registry.registerNamespace('editorSidePanel')

    // Automation data providers
    $registry.register('application', new AutomationApplicationType(context))
    $registry.register(
      'lastViewedItem',
      new AutomationWorkflowLastViewedItemType(context)
    )
    $registry.register(
      'automationDataProvider',
      new PreviousNodeDataProviderType(context)
    )
    $registry.register(
      'automationDataProvider',
      new CurrentIterationDataProviderType(context)
    )
    $registry.register(
      'automationDataProvider',
      new CurrentNodeDataProviderType(context)
    )

    // Automation node types
    $registry.register(
      'node',
      new LocalBaserowRowsCreatedTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new LocalBaserowRowsUpdatedTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new LocalBaserowRowsDeletedTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new LocalBaserowFieldsUpdatedTriggerNodeType(context)
    )
    $registry.register('node', new CoreHTTPTriggerNodeType(context))
    $registry.register('node', new CoreInboundEmailTriggerNodeType(context))
    $registry.register('node', new LocalBaserowCreateRowActionNodeType(context))
    $registry.register(
      'node',
      new LocalBaserowCreateRowsActionNodeType(context)
    )
    $registry.register('node', new LocalBaserowUpdateRowActionNodeType(context))
    $registry.register(
      'node',
      new LocalBaserowUpdateRowsActionNodeType(context)
    )
    $registry.register('node', new CoreHTTPRequestActionNodeType(context))
    $registry.register('node', new CoreSMTPEmailActionNodeType(context))
    $registry.register('node', new CoreRouterActionNodeType(context))
    $registry.register('node', new CoreGotoActionNodeType(context))
    $registry.register('node', new CoreWaitActionNodeType(context))
    $registry.register('node', new CoreResponseActionNodeType(context))
    $registry.register('node', new CoreIteratorActionNodeType(context))
    $registry.register('node', new CoreCSVFileReaderActionNodeType(context))
    $registry.register('node', new CoreStartWorkflowActionNodeType(context))
    $registry.register('node', new SlackWriteMessageActionNodeType(context))
    $registry.register('node', new GoogleGmailSendEmailActionNodeType(context))
    $registry.register('node', new GoogleDriveListFilesActionNodeType(context))
    $registry.register('node', new GoogleDriveGetFileActionNodeType(context))
    $registry.register(
      'node',
      new GoogleDriveDownloadFileActionNodeType(context)
    )
    $registry.register('node', new GoogleDriveExportFileActionNodeType(context))
    $registry.register('node', new GoogleDriveUploadFileActionNodeType(context))
    $registry.register('node', new GoogleDriveCopyFileActionNodeType(context))
    $registry.register(
      'node',
      new GoogleDriveCreateFolderActionNodeType(context)
    )
    $registry.register('node', new GoogleDriveNewFileTriggerNodeType(context))
    $registry.register(
      'node',
      new GoogleDriveUpdatedFileTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new GoogleDocsCreateDocumentActionNodeType(context)
    )
    $registry.register(
      'node',
      new GoogleDocsDocumentUpdatedTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new GoogleDocsDocumentCreatedTriggerNodeType(context)
    )
    $registry.register(
      'node',
      new GoogleDocsReadDocumentActionNodeType(context)
    )
    $registry.register('node', new GoogleDocsAppendTextActionNodeType(context))
    $registry.register('node', new GoogleDocsReplaceTextActionNodeType(context))
    $registry.register(
      'node',
      new GoogleDocsCreateFromTemplateActionNodeType(context)
    )
    $registry.register('node', new LocalBaserowDeleteRowActionNodeType(context))
    $registry.register('node', new LocalBaserowGetRowActionNodeType(context))
    $registry.register('node', new LocalBaserowListRowsActionNodeType(context))
    $registry.register(
      'node',
      new LocalBaserowAggregateRowsActionNodeType(context)
    )
    $registry.register('node', new CorePeriodicTriggerNodeType(context))
    $registry.register('node', new CoreManualTriggerNodeType(context))
    $registry.register('node', new AIAgentActionNodeType(context))

    // Automation node recipes: menu entries that insert pre-configured nodes
    $registry.register(
      'automationNodeRecipe',
      new ForLoopNodeRecipeType(context)
    )
    $registry.register(
      'automationNodeRecipe',
      new WhileLoopNodeRecipeType(context)
    )

    // Automation job types
    $registry.register('job', new DuplicateAutomationWorkflowJobType(context))
    $registry.register('job', new PublishAutomationWorkflowJobType(context))
    $registry.register(
      'notification',
      new WorkflowDisabledNotificationType(context)
    )

    // Automation settings
    $registry.registerNamespace('automationSettings')
    $registry.register(
      'automationSettings',
      new GeneralAutomationSettingsType(context)
    )
    $registry.register(
      'automationSettings',
      new IntegrationsAutomationSettingsType(context)
    )

    // Automation editor side panels
    $registry.register('editorSidePanel', new NodeEditorSidePanelType(context))
    $registry.register(
      'editorSidePanel',
      new HistoryEditorSidePanelType(context)
    )

    // Automation search type
    searchTypeRegistry.register(new AutomationSearchType(context))

    // Automation guided tour
    $registry.register('guidedTour', new AutomationGuidedTourType(context))
  },
})
