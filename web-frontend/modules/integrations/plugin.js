import {
  GoogleSheetsCreateSpreadsheetServiceType,
  GoogleSheetsGetSpreadsheetServiceType,
  GoogleSheetsListWorksheetsServiceType,
  GoogleSheetsCreateWorksheetServiceType,
  GoogleSheetsRenameWorksheetServiceType,
  GoogleSheetsDeleteWorksheetServiceType,
  GoogleSheetsReadRangeServiceType,
  GoogleSheetsListRowsServiceType,
  GoogleSheetsFindRowsServiceType,
  GoogleSheetsAppendRowsServiceType,
  GoogleSheetsUpdateRangeServiceType,
  GoogleSheetsBatchUpdateValuesServiceType,
  GoogleSheetsClearRangeServiceType,
  GoogleSheetsInsertRowsServiceType,
  GoogleSheetsDeleteRowsServiceType,
} from '@baserow/modules/integrations/google/sheetsServiceTypes'
import { GoogleIntegrationType } from '@baserow/modules/integrations/google/integrationTypes'
import { GoogleGmailSendEmailServiceType } from '@baserow/modules/integrations/google/serviceTypes'
import { defineNuxtPlugin } from '#app'

import { LocalBaserowIntegrationType } from '@baserow/modules/integrations/localBaserow/integrationTypes'
import {
  SMTPIntegrationType,
  HTTPAuthIntegrationType,
} from '@baserow/modules/integrations/core/integrationTypes'
import { AIIntegrationType } from '@baserow/modules/integrations/ai/integrationTypes'
import {
  LocalBaserowGetRowServiceType,
  LocalBaserowListRowsServiceType,
  LocalBaserowAggregateRowsServiceType,
  LocalBaserowCreateRowsServiceType,
  LocalBaserowCreateRowServiceType,
  LocalBaserowDeleteRowServiceType,
  LocalBaserowUpdateRowServiceType,
  LocalBaserowUpdateRowsServiceType,
  LocalBaserowRowsCreatedTriggerServiceType,
  LocalBaserowRowsUpdatedTriggerServiceType,
  LocalBaserowRowsDeletedTriggerServiceType,
  LocalBaserowFieldsUpdatedTriggerServiceType,
} from '@baserow/modules/integrations/localBaserow/serviceTypes'
import {
  CoreCSVFileReaderServiceType,
  CoreInboundEmailTriggerServiceType,
  CoreHTTPRequestServiceType,
  CoreHTTPDataSourceServiceType,
  CorePeriodicTriggerServiceType,
  CoreRouterServiceType,
  CoreGotoServiceType,
  CoreWaitServiceType,
  CoreSMTPEmailServiceType,
  CoreHTTPTriggerServiceType,
  CoreIteratorServiceType,
  CoreStartWorkflowServiceType,
  CoreManualTriggerServiceType,
  CoreResponseServiceType,
} from '@baserow/modules/integrations/core/serviceTypes'
import { AIAgentServiceType } from '@baserow/modules/integrations/ai/serviceTypes'
import { SlackWriteMessageServiceType } from '@baserow/modules/integrations/slack/serviceTypes'
import { SlackBotIntegrationType } from '@baserow/modules/integrations/slack/integrationTypes'
import { MicrosoftIntegrationType } from '@baserow/modules/integrations/microsoft/integrationTypes'
import { AIAgentAIProviderModelFeatureType } from '@baserow/modules/integrations/ai/aiProviderModelFeatureTypes'

export default defineNuxtPlugin({
  dependsOn: ['core'],
  setup(nuxtApp) {
    const { $registry } = nuxtApp

    const context = { app: nuxtApp }

    $registry.register('integration', new LocalBaserowIntegrationType(context))
    $registry.register('integration', new SMTPIntegrationType(context))
    $registry.register('integration', new HTTPAuthIntegrationType(context))
    $registry.register('integration', new GoogleIntegrationType(context))
    $registry.register('service', new GoogleGmailSendEmailServiceType(context))
    $registry.register(
      'service',
      new GoogleSheetsCreateSpreadsheetServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsGetSpreadsheetServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsListWorksheetsServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsCreateWorksheetServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsRenameWorksheetServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsDeleteWorksheetServiceType(context)
    )
    $registry.register('service', new GoogleSheetsReadRangeServiceType(context))
    $registry.register('service', new GoogleSheetsListRowsServiceType(context))
    $registry.register('service', new GoogleSheetsFindRowsServiceType(context))
    $registry.register(
      'service',
      new GoogleSheetsAppendRowsServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsUpdateRangeServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsBatchUpdateValuesServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsClearRangeServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsInsertRowsServiceType(context)
    )
    $registry.register(
      'service',
      new GoogleSheetsDeleteRowsServiceType(context)
    )
    $registry.register('integration', new AIIntegrationType(context))
    $registry.register('integration', new SlackBotIntegrationType(context))
    $registry.register('integration', new MicrosoftIntegrationType(context))

    $registry.register(
      'aiProviderModelFeature',
      new AIAgentAIProviderModelFeatureType(context)
    )

    $registry.register('service', new LocalBaserowGetRowServiceType(context))
    $registry.register('service', new LocalBaserowListRowsServiceType(context))
    $registry.register(
      'service',
      new LocalBaserowAggregateRowsServiceType(context)
    )
    $registry.register('service', new LocalBaserowCreateRowServiceType(context))
    $registry.register(
      'service',
      new LocalBaserowCreateRowsServiceType(context)
    )
    $registry.register('service', new LocalBaserowUpdateRowServiceType(context))
    $registry.register(
      'service',
      new LocalBaserowUpdateRowsServiceType(context)
    )
    $registry.register('service', new LocalBaserowDeleteRowServiceType(context))
    $registry.register('service', new CoreHTTPRequestServiceType(context))
    $registry.register('service', new CoreSMTPEmailServiceType(context))
    $registry.register('service', new CoreRouterServiceType(context))
    $registry.register('service', new CoreGotoServiceType(context))
    $registry.register('service', new CoreWaitServiceType(context))
    $registry.register('service', new CoreHTTPTriggerServiceType(context))
    $registry.register(
      'service',
      new CoreInboundEmailTriggerServiceType(context)
    )
    $registry.register('service', new CoreManualTriggerServiceType(context))
    $registry.register('service', new CoreIteratorServiceType(context))
    $registry.register('service', new CoreCSVFileReaderServiceType(context))
    $registry.register('service', new CoreHTTPDataSourceServiceType(context))
    $registry.register('service', new CoreStartWorkflowServiceType(context))
    $registry.register('service', new CoreResponseServiceType(context))
    $registry.register('service', new AIAgentServiceType(context))
    $registry.register('service', new CorePeriodicTriggerServiceType(context))
    $registry.register('service', new SlackWriteMessageServiceType(context))
    $registry.register(
      'service',
      new LocalBaserowRowsCreatedTriggerServiceType(context)
    )
    $registry.register(
      'service',
      new LocalBaserowRowsUpdatedTriggerServiceType(context)
    )
    $registry.register(
      'service',
      new LocalBaserowRowsDeletedTriggerServiceType(context)
    )
    $registry.register(
      'service',
      new LocalBaserowFieldsUpdatedTriggerServiceType(context)
    )
  },
})
