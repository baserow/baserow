import {
  GoogleSheetsCreateSpreadsheetServiceType,
  GoogleSheetsCreateWorksheetServiceType,
  GoogleSheetsRenameWorksheetServiceType,
  GoogleSheetsDeleteWorksheetServiceType,
  GoogleSheetsAppendRowsServiceType,
  GoogleSheetsUpdateRangeServiceType,
  GoogleSheetsBatchUpdateValuesServiceType,
  GoogleSheetsClearRangeServiceType,
  GoogleSheetsInsertRowsServiceType,
  GoogleSheetsDeleteRowsServiceType,
} from '@baserow/modules/integrations/google/sheetsServiceTypes'
import { WorkflowActionType } from '@baserow/modules/core/workflowActionTypes'
import NotificationWorkflowActionForm from '@baserow/modules/builder/components/workflowAction/NotificationWorkflowActionForm.vue'
import OpenPageWorkflowActionForm from '@baserow/modules/builder/components/workflowAction/OpenPageWorkflowActionForm'
import WorkflowActionWithService from '@baserow/modules/builder/components/workflowAction/WorkflowActionWithService.vue'
import RefreshDataSourceWorkflowActionForm from '@baserow/modules/builder/components/workflowAction/RefreshDataSourceWorkflowActionForm.vue'
import {
  CoreCSVFileReaderServiceType,
  CoreHTTPRequestServiceType,
  CoreSMTPEmailServiceType,
  CoreStartWorkflowServiceType,
} from '@baserow/modules/integrations/core/serviceTypes'
import {
  LocalBaserowCreateRowServiceType,
  LocalBaserowCreateRowsServiceType,
  LocalBaserowUpdateRowServiceType,
  LocalBaserowUpdateRowsServiceType,
  LocalBaserowDeleteRowServiceType,
} from '@baserow/modules/integrations/localBaserow/serviceTypes'
import { AIAgentServiceType } from '@baserow/modules/integrations/ai/serviceTypes'

import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import resolveElementUrl from '@baserow/modules/builder/utils/urlResolution'
import { ensureString } from '@baserow/modules/core/utils/validator'
import { pathParametersInError } from '@baserow/modules/builder/utils/params'
import { handleDispatchError } from '@baserow/modules/builder/utils/error'
import { SlackWriteMessageServiceType } from '@baserow/modules/integrations/slack/serviceTypes'
import { GoogleGmailSendEmailServiceType } from '@baserow/modules/integrations/google/serviceTypes'
import { FF_BUILDER_PAGE_MODAL } from '@baserow/modules/core/plugins/featureFlags'

export class NotificationWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'notification'
  }

  getOrder() {
    return 10
  }

  get icon() {
    return 'iconoir-chat-bubble-empty'
  }

  get form() {
    return NotificationWorkflowActionForm
  }

  get label() {
    return this.app.$i18n.t('workflowActionTypes.notificationLabel')
  }

  get description() {
    return this.app.$i18n.t('workflowActionTypes.notificationDescription')
  }

  getErrorMessage(workflowAction, applicationContext) {
    if (
      !workflowAction.title?.formula &&
      !workflowAction.description?.formula
    ) {
      return this.app.$i18n.t(
        'workflowActionTypes.errorNotificationContentMissing'
      )
    }

    return super.getErrorMessage(workflowAction, applicationContext)
  }

  execute({ workflowAction: { title, description }, resolveFormula }) {
    return this.app.$store.dispatch('builderToast/info', {
      title: ensureString(resolveFormula(title)),
      titleFormat: title?.format,
      message: ensureString(resolveFormula(description)),
      messageFormat: description?.format,
    })
  }

  getDataSchema(applicationContext, workflowAction) {
    return null
  }
}

export class OpenPageWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'open_page'
  }

  getOrder() {
    return 15
  }

  get icon() {
    return 'iconoir-open-in-window'
  }

  get form() {
    return OpenPageWorkflowActionForm
  }

  get label() {
    return this.app.$i18n.t('workflowActionTypes.openPageLabel')
  }

  get description() {
    return this.app.$i18n.t('workflowActionTypes.openPageDescription')
  }

  /**
   * Returns whether the open page configuration is valid or not.
   * @param {object} workflowAction - The workflow action to validate.
   * @param {object} param An object containing application context data.
   * @returns true if the open page action is in error
   */
  getErrorMessage(workflowAction, applicationContext) {
    if (workflowAction.navigation_type === 'page') {
      if (!workflowAction.navigate_to_page_id) {
        return this.app.$i18n.t(
          'workflowActionTypes.errorNavigateToPageMissing'
        )
      }
      const visiblePages = this.app.$store.getters['page/getVisiblePages'](
        applicationContext.builder
      )
      if (pathParametersInError(workflowAction, visiblePages)) {
        return this.app.$i18n.t('workflowActionTypes.errorPageParameterInError')
      }
    } else if (
      workflowAction.navigation_type === 'custom' &&
      !workflowAction.navigate_to_url.formula
    ) {
      return this.app.$i18n.t('workflowActionTypes.errorNavigationUrlMissing')
    }

    return super.getErrorMessage(workflowAction, applicationContext)
  }

  /**
   * Navigates to the page or URL. With the `modal` target, displays the page in a
   * modal instead and resolves only once it closes, so the following actions run
   * on this page after the visitor is done with the modal.
   */
  execute({
    workflowAction,
    applicationContext,
    resolveFormula,
    setDispatching,
  }) {
    const { builder, mode, pageModal } = applicationContext
    const url = resolveElementUrl(
      workflowAction,
      builder,
      this.app.$store.getters['page/getVisiblePages'](builder),
      resolveFormula,
      mode
    )

    if (mode === 'editing' || !url) {
      return
    }

    if (
      workflowAction.target === 'modal' &&
      workflowAction.navigation_type === 'page' &&
      pageModal
    ) {
      return pageModal.open(url, { onShown: () => setDispatching?.(false) })
    }

    if (url === this.app.$router.currentRoute.value?.fullPath) {
      // Return early because the user is already on the page.
      return
    }

    if (workflowAction.target !== 'blank') {
      if (!url.startsWith('/')) {
        window.location.href = url
      } else {
        this.app.$router.push(url)
      }
    } else {
      window.open(
        url,
        '_blank',
        !url.startsWith('/') ? 'noopener,noreferrer' : ''
      )
    }
  }

  getDataSchema(applicationContext, workflowAction) {
    return null
  }
}

export class LogoutWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'logout'
  }

  getOrder() {
    return 20
  }

  get icon() {
    return 'iconoir-log-out'
  }

  get form() {
    return null
  }

  get label() {
    return this.app.$i18n.t('workflowActionTypes.logoutLabel')
  }

  get description() {
    return this.app.$i18n.t('workflowActionTypes.logoutDescription')
  }

  execute({ applicationContext }) {
    return this.app.$store.dispatch('userSourceUser/logoff', {
      application: applicationContext.builder,
    })
  }

  getDataSchema(applicationContext, workflowAction) {
    return null
  }
}

export class CloseModalWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'close_modal'
  }

  getOrder() {
    return 22
  }

  get icon() {
    return 'iconoir-xmark'
  }

  get form() {
    return null
  }

  get label() {
    return this.app.$i18n.t('workflowActionTypes.closeModalLabel')
  }

  get description() {
    return this.app.$i18n.t('workflowActionTypes.closeModalDescription')
  }

  isEnabled() {
    return this.app.$featureFlagIsEnabled(FF_BUILDER_PAGE_MODAL)
  }

  /**
   * Closes the modal the page is displayed in. Does nothing when the page isn't
   * displayed in a modal, e.g. when it's opened directly.
   */
  execute({ applicationContext: { mode, pageModal, inPageModal } }) {
    if (mode === 'editing' || !inPageModal || !pageModal) {
      return
    }
    return pageModal.close()
  }

  getDataSchema(applicationContext, workflowAction) {
    return null
  }
}

export class RefreshDataSourceWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'refresh_data_source'
  }

  getOrder() {
    return 25
  }

  get icon() {
    return 'iconoir-refresh'
  }

  get form() {
    return RefreshDataSourceWorkflowActionForm
  }

  get label() {
    return this.app.$i18n.t('workflowActionTypes.refreshDataSourceLabel')
  }

  get description() {
    return this.app.$i18n.t('workflowActionTypes.refreshDataSourceDescription')
  }

  getErrorMessage(workflowAction, applicationContext) {
    if (!workflowAction.data_source_id) {
      return this.app.$i18n.t('workflowActionTypes.errorDataSourceMissing')
    }

    return super.getErrorMessage(workflowAction, applicationContext)
  }

  async execute({ workflowAction, applicationContext }) {
    const {
      workflowActionContext: { dataSourcePage },
    } = applicationContext
    dataSourcePage.elements
      .filter((element) => {
        return element.data_source_id === workflowAction.data_source_id
      })
      .map(async (element) => {
        await this.app.$store.dispatch(
          'elementContent/triggerElementContentReset',
          { element }
        )
      })

    const dispatchContext = DataProviderType.getAllDataSourceDispatchContext(
      this.app.$registry.getAll('builderDataProvider'),
      { ...applicationContext }
    )

    try {
      await this.app.$store.dispatch(
        'dataSourceContent/fetchPageDataSourceContentById',
        {
          page: dataSourcePage,
          dataSourceId: workflowAction.data_source_id,
          dispatchContext,
          mode: applicationContext.mode,
          replace: true,
        }
      )
    } catch (error) {
      const dataSource = this.app.$store.getters[
        'dataSource/getPageDataSourceById'
      ](applicationContext.page, workflowAction.data_source_id)
      handleDispatchError(
        error,
        this.app,
        this.app.$i18n.t('builderToast.errorDataSourceDispatch', {
          name: dataSource.name,
        })
      )
    }
  }

  getDataSchema(workflowAction) {
    return null
  }
}

export class WorkflowActionServiceType extends WorkflowActionType {
  get form() {
    return WorkflowActionWithService
  }

  /**
   * Whether the form should offer an integration dropdown. False for services
   * that offer one themselves.
   */
  get picksIntegration() {
    return false
  }

  get label() {
    return this.serviceType.name
  }

  get description() {
    return this.serviceType.description
  }

  get icon() {
    return this.serviceType.icon
  }

  get image() {
    return this.serviceType.image
  }

  get group() {
    return this.serviceType.group
  }

  execute({ workflowAction: { id }, applicationContext, resolveFormula }) {
    const data = DataProviderType.getAllActionDispatchContext(
      this.app.$registry.getAll('builderDataProvider'),
      applicationContext
    )
    const files = {}
    const result = Object.fromEntries(
      Object.entries(data).map(([key, value]) => {
        if (Array.isArray(value)) {
          Object.assign(files, value[1])
          return [key, value[0]]
        }
        return [key, value]
      })
    )
    return this.app.$store.dispatch('builderWorkflowAction/dispatchAction', {
      workflowActionId: id,
      data: result,
      files,
    })
  }

  getDataSchema(workflowAction) {
    if (!workflowAction.service) {
      return null
    }

    const serviceSchema = this.serviceType.getDataSchema(workflowAction.service)

    if (serviceSchema) {
      return {
        ...serviceSchema,
        title: this.label,
      }
    }
    return null
  }

  /**
   * Validate the service using workspace and integration configuration in the
   * editor. Preview and public pages do not load integration settings.
   *
   * @param {object} workflowAction The workflow action with its service.
   * @param {object} applicationContext The owning workspace, builder, and mode.
   * @returns {string|null} The first service or action configuration error.
   */
  getErrorMessage(workflowAction, applicationContext) {
    const isEditing = applicationContext?.mode === 'editing'
    const serviceError = this.serviceType.getErrorMessage({
      service: workflowAction.service,
      // Outside the editor, missing integration overrides must not turn a valid
      // action into a configuration error and hide its element.
      workspace: isEditing ? applicationContext.workspace : undefined,
      application: isEditing ? applicationContext.builder : undefined,
    })

    if (serviceError) {
      return serviceError
    }

    return super.getErrorMessage(workflowAction, applicationContext)
  }

  prepareValuePath(workflowAction, path) {
    return this.serviceType.prepareValuePath(workflowAction.service, path)
  }

  returnsList(workflowAction) {
    return Boolean(this.serviceType.returnsList(workflowAction.service))
  }

  get serviceType() {
    throw new Error('This method must be implemented')
  }

  isDeactivatedReason({ workspace }) {
    const serviceReason = this.serviceType.isDeactivatedReason({ workspace })
    if (serviceReason) {
      return serviceReason
    }
    return null
  }

  getDeactivatedClickModal({ workspace }) {
    return this.serviceType.getDeactivatedClickModal({ workspace })
  }
}

/**
 * A Local Baserow action reaches its tables through an integration, which the
 * action itself chooses.
 */
export class LocalBaserowWorkflowActionServiceType extends WorkflowActionServiceType {
  get picksIntegration() {
    return true
  }
}

export class CoreHTTPRequestWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'http_request'
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreHTTPRequestServiceType.getType()
    )
  }

  getOrder() {
    return 47
  }
}

export class CoreSMTPEmailWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'smtp_email'
  }

  get serviceType() {
    return this.app.$registry.get('service', CoreSMTPEmailServiceType.getType())
  }

  getOrder() {
    return 48
  }
}

export class CoreCSVFileReaderWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'csv_file_reader'
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreCSVFileReaderServiceType.getType()
    )
  }

  getOrder() {
    return 75
  }
}

export class CoreStartWorkflowWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'start_workflow'
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreStartWorkflowServiceType.getType()
    )
  }

  getOrder() {
    return 46
  }
}

export class CreateRowWorkflowActionType extends LocalBaserowWorkflowActionServiceType {
  static getType() {
    return 'create_row'
  }

  getOrder() {
    return 30
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowCreateRowServiceType.getType()
    )
  }
}

export class LocalBaserowCreateRowsWorkflowActionType extends LocalBaserowWorkflowActionServiceType {
  static getType() {
    return 'local_baserow_create_rows'
  }

  getOrder() {
    return 35
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowCreateRowsServiceType.getType()
    )
  }

  returnsList(workflowAction) {
    return true
  }
}

export class UpdateRowWorkflowActionType extends LocalBaserowWorkflowActionServiceType {
  static getType() {
    return 'update_row'
  }

  getOrder() {
    return 40
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowUpdateRowServiceType.getType()
    )
  }
}

export class LocalBaserowUpdateRowsWorkflowActionType extends LocalBaserowWorkflowActionServiceType {
  static getType() {
    return 'local_baserow_update_rows'
  }

  getOrder() {
    return 42
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowUpdateRowsServiceType.getType()
    )
  }

  returnsList(workflowAction) {
    return true
  }
}

export class DeleteRowWorkflowActionType extends LocalBaserowWorkflowActionServiceType {
  static getType() {
    return 'delete_row'
  }

  getOrder() {
    return 45
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowDeleteRowServiceType.getType()
    )
  }
}

export class AIAgentWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'ai_agent'
  }

  getOrder() {
    return 70
  }

  get serviceType() {
    return this.app.$registry.get('service', AIAgentServiceType.getType())
  }
}

export class SlackWriteMessageWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'slack_write_message'
  }

  getOrder() {
    return 90
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      SlackWriteMessageServiceType.getType()
    )
  }
}

export class GoogleGmailSendEmailWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_gmail_send_email'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-mail'
  }
  get name() {
    return this.app.$i18n.t('googleGmail.name')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleGmailSendEmailServiceType.getType()
    )
  }
}

export class GoogleSheetsCreateSpreadsheetWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_create_spreadsheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_create_spreadsheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsCreateSpreadsheetServiceType.getType()
    )
  }
}

export class GoogleSheetsCreateWorksheetWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_create_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_create_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsCreateWorksheetServiceType.getType()
    )
  }
}

export class GoogleSheetsRenameWorksheetWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_rename_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_rename_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsRenameWorksheetServiceType.getType()
    )
  }
}

export class GoogleSheetsDeleteWorksheetWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_delete_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_delete_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsDeleteWorksheetServiceType.getType()
    )
  }
}

export class GoogleSheetsAppendRowsWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_append_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_append_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsAppendRowsServiceType.getType()
    )
  }
}

export class GoogleSheetsUpdateRangeWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_update_range'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_update_range')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsUpdateRangeServiceType.getType()
    )
  }
}

export class GoogleSheetsBatchUpdateValuesWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_batch_update_values'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_batch_update_values')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsBatchUpdateValuesServiceType.getType()
    )
  }
}

export class GoogleSheetsClearRangeWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_clear_range'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_clear_range')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsClearRangeServiceType.getType()
    )
  }
}

export class GoogleSheetsInsertRowsWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_insert_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_insert_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsInsertRowsServiceType.getType()
    )
  }
}

export class GoogleSheetsDeleteRowsWorkflowActionType extends WorkflowActionServiceType {
  static getType() {
    return 'google_sheets_delete_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 95
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_delete_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsDeleteRowsServiceType.getType()
    )
  }
}
