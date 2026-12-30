import {
  ServiceType,
  DataSourceServiceTypeMixin,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import GoogleSheetsServiceForm from '@baserow/modules/integrations/google/components/GoogleSheetsServiceForm'

class GoogleSheetsServiceType extends ServiceType {
  isDeactivatedReason() {
    return this.integrationType.isEnabled()
      ? null
      : this.app.$i18n.t('googleIntegration.featureDisabled')
  }
  get name() {
    return this.app.$i18n.t(`googleSheets.${this.constructor.getType()}`)
  }
  get description() {
    return this.app.$i18n.t('googleSheets.description')
  }
  get icon() {
    return 'iconoir-table'
  }
  get integrationType() {
    return this.app.$registry.get('integration', 'google')
  }
  get formComponent() {
    return GoogleSheetsServiceForm
  }
  getDataSchema(service) {
    return service.schema
  }
  getResult(service, data) {
    return data
  }
  getErrorMessage({ service }) {
    const disabledReason = this.isDeactivatedReason()
    if (disabledReason) return disabledReason
    if (service && !service.integration_id)
      return this.app.$i18n.t('googleGmail.integrationRequired')
    return super.getErrorMessage({ service })
  }
}

export class GoogleSheetsCreateSpreadsheetServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_create_spreadsheet'
  }
  get formulaFields() {
    return ['title']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsGetSpreadsheetServiceType extends DataSourceServiceTypeMixin(
  GoogleSheetsServiceType
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  static getType() {
    return 'google_sheets_get_spreadsheet'
  }
  get formulaFields() {
    return ['spreadsheet']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsListWorksheetsServiceType extends DataSourceServiceTypeMixin(
  GoogleSheetsServiceType
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  static getType() {
    return 'google_sheets_list_worksheets'
  }
  get formulaFields() {
    return ['spreadsheet']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsCreateWorksheetServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_create_worksheet'
  }
  get formulaFields() {
    return ['spreadsheet', 'title']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsRenameWorksheetServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_rename_worksheet'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet_id', 'title']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsDeleteWorksheetServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_delete_worksheet'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet_id']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsReadRangeServiceType extends DataSourceServiceTypeMixin(
  GoogleSheetsServiceType
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  static getType() {
    return 'google_sheets_read_range'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet', 'cell_range']
  }
  get optionFields() {
    return {
      value_render_option: ['FORMATTED_VALUE', 'UNFORMATTED_VALUE', 'FORMULA'],
      date_time_render_option: ['SERIAL_NUMBER', 'FORMATTED_STRING'],
    }
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsListRowsServiceType extends DataSourceServiceTypeMixin(
  GoogleSheetsServiceType
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  static getType() {
    return 'google_sheets_list_rows'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet', 'start_row', 'limit', 'last_column']
  }
  get optionFields() {
    return {
      value_render_option: ['FORMATTED_VALUE', 'UNFORMATTED_VALUE', 'FORMULA'],
      date_time_render_option: ['SERIAL_NUMBER', 'FORMATTED_STRING'],
    }
  }
  get hasHeaders() {
    return true
  }
}

export class GoogleSheetsFindRowsServiceType extends DataSourceServiceTypeMixin(
  GoogleSheetsServiceType
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  static getType() {
    return 'google_sheets_find_rows'
  }
  get formulaFields() {
    return [
      'spreadsheet',
      'worksheet',
      'start_row',
      'limit',
      'last_column',
      'match_column',
      'match_value',
    ]
  }
  get optionFields() {
    return {
      value_render_option: ['FORMATTED_VALUE', 'UNFORMATTED_VALUE', 'FORMULA'],
      date_time_render_option: ['SERIAL_NUMBER', 'FORMATTED_STRING'],
    }
  }
  get hasHeaders() {
    return true
  }
}

export class GoogleSheetsAppendRowsServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_append_rows'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet', 'cell_range', 'values']
  }
  get optionFields() {
    return { value_input_option: ['RAW', 'USER_ENTERED'] }
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsUpdateRangeServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_update_range'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet', 'cell_range', 'values']
  }
  get optionFields() {
    return { value_input_option: ['RAW', 'USER_ENTERED'] }
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsBatchUpdateValuesServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_batch_update_values'
  }
  get formulaFields() {
    return ['spreadsheet', 'data']
  }
  get optionFields() {
    return { value_input_option: ['RAW', 'USER_ENTERED'] }
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsClearRangeServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_clear_range'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet', 'cell_range']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsInsertRowsServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_insert_rows'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet_id', 'start_row', 'count']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

export class GoogleSheetsDeleteRowsServiceType extends WorkflowActionServiceTypeMixin(
  GoogleSheetsServiceType
) {
  static getType() {
    return 'google_sheets_delete_rows'
  }
  get formulaFields() {
    return ['spreadsheet', 'worksheet_id', 'start_row', 'count']
  }
  get optionFields() {
    return {}
  }
  get hasHeaders() {
    return false
  }
}

/** Output fields available in database formulas before an action is configured. */
export function googleSheetsWriteSchema(type) {
  const number = { type: 'number' }
  const text = { type: 'string' }
  const worksheetProperties = {
    type: 'object',
    properties: { sheetId: number, title: text },
  }
  const rangeUpdate = {
    type: 'object',
    properties: {
      updatedRange: text,
      updatedRows: number,
      updatedCells: number,
    },
  }
  const common = { spreadsheetId: text }
  const fields = {
    google_sheets_create_spreadsheet: {
      spreadsheetUrl: text,
      properties: {
        type: 'object',
        properties: { title: text, locale: text, timeZone: text },
      },
      worksheets: { type: 'array', items: worksheetProperties },
    },
    google_sheets_create_worksheet: { worksheetProperties },
    google_sheets_rename_worksheet: { worksheetId: number },
    google_sheets_delete_worksheet: { worksheetId: number },
    google_sheets_append_rows: {
      updates: rangeUpdate,
      firstRow: number,
      lastRow: number,
    },
    google_sheets_update_range: {
      updatedRange: text,
      updatedRows: number,
      updatedColumns: number,
      updatedCells: number,
      firstRow: number,
      lastRow: number,
    },
    google_sheets_batch_update_values: {
      totalUpdatedRows: number,
      totalUpdatedCells: number,
      responses: { type: 'array', items: rangeUpdate },
    },
    google_sheets_clear_range: { clearedRange: text },
    google_sheets_insert_rows: {
      worksheetId: number,
      firstRow: number,
      lastRow: number,
      affectedRows: number,
    },
    google_sheets_delete_rows: {
      worksheetId: number,
      firstRow: number,
      lastRow: number,
      affectedRows: number,
    },
  }
  return { type: 'object', properties: { ...common, ...fields[type] } }
}
