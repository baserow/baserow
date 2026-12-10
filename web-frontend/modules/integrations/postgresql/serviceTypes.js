import {
  DataSourceServiceTypeMixin,
  ServiceType,
} from '@baserow/modules/core/serviceTypes'
import { PostgreSQLIntegrationType } from '@baserow/modules/integrations/postgresql/integrationTypes'
import PostgreSQLQueryServiceForm from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryServiceForm'
import LocalBaserowAdhocHeader from '@baserow/modules/integrations/localBaserow/components/integrations/LocalBaserowAdhocHeader'
import postgresqlImage from '@baserow/modules/integrations/postgresql/assets/images/postgresql.svg?url'
import {
  POSTGRESQL_QUERY_MAX_RESULT_LIMIT,
  POSTGRESQL_QUERY_TYPE,
} from '@baserow/modules/integrations/core/enums'
import { toFormulaStringLiteral } from '@baserow/modules/core/formula'
import { uuid } from '@baserow/modules/core/utils/string'
import { getFormulaText } from '@baserow/modules/integrations/core/formulaText'
import { splitQuery } from '@baserow/modules/integrations/postgresql/postgresqlQuery'

/**
 * Reads the rows of a query, which only reads, from the database of a
 * PostgreSQL integration: the first row, or a page of them as a list.
 */
export class PostgreSQLQueryServiceType extends DataSourceServiceTypeMixin(
  ServiceType
) {
  static getType() {
    return POSTGRESQL_QUERY_TYPE
  }

  get name() {
    return this.app.$i18n.t('serviceType.postgresqlQuery')
  }

  get description() {
    return this.app.$i18n.t('serviceType.postgresqlQueryDescription')
  }

  get icon() {
    return 'iconoir-database'
  }

  get image() {
    return postgresqlImage
  }

  get integrationType() {
    return this.app.$registry.get(
      'integration',
      PostgreSQLIntegrationType.getType()
    )
  }

  get canBeTested() {
    return true
  }

  get hasOwnTestButton() {
    return true
  }

  getDescription(service, application) {
    // Each value shows as the text of its formula, like the HTTP url does.
    const parameters = service.parameters || []
    const formulas = Object.fromEntries(
      parameters.map(({ key, value }) => [key, value])
    )
    const query = splitQuery(service.query || '', Object.keys(formulas))
      .map(({ key, text }) =>
        key
          ? getFormulaText(this.app, {
              formula: formulas[key]?.formula || '',
              mode: formulas[key]?.mode,
            }).trim()
          : text
      )
      .join('')
      .replace(/\s+/g, ' ')
      .trim()
    return query || this.name
  }

  getErrorMessage({ service }) {
    // The query isn't returned in public mode, where nothing is checked.
    if (service?.query === undefined) {
      return super.getErrorMessage({ service })
    }

    if (!service.integration_id) {
      return this.app.$i18n.t('serviceType.errorNoIntegrationSelected')
    }

    if (!service.query.trim()) {
      return this.app.$i18n.t('serviceType.errorPostgreSQLQueryMissing')
    }

    if (service.columns_error) {
      return service.columns_error
    }

    return super.getErrorMessage({ service })
  }

  /**
   * The filtering, sorting and searching a page visitor can do on a collection
   * element. The backend describes each column as a Baserow field in its schema
   * property's `metadata`, so the controls of a Baserow table are used.
   */
  get adhocHeaderComponent() {
    return LocalBaserowAdhocHeader
  }

  getDataSchema(service) {
    return service.schema
  }

  returnsList(service) {
    return Boolean(service?.returns_list)
  }

  /**
   * The rows of a query without an `id` column are given their position as
   * `_id`, which then identifies them. Rows whose columns aren't known yet
   * get it too, as the backend decides from the columns alone.
   */
  getIdProperty(service, record) {
    const properties = this.getDataSchema(service)?.items?.properties || {}
    return 'id' in properties ? 'id' : '_id'
  }

  getRecordName(service, record) {
    return record?.name ?? record?.id ?? record?._id ?? ''
  }

  parseRecordId(value) {
    // A row's id can be text as much as a number.
    return value === '' || value === null || value === undefined
      ? null
      : `${value}`
  }

  getRecordIdDataType(service) {
    return 'string'
  }

  getMaxResultLimit(service) {
    return POSTGRESQL_QUERY_MAX_RESULT_LIMIT
  }

  /**
   * A column per column of the query holding a plain value.
   */
  getDefaultCollectionFields(service) {
    const properties = this.getDataSchema(service)?.items?.properties || {}
    return Object.entries(properties)
      .filter(
        ([name, property]) =>
          name !== '_id' &&
          !name.includes('.') &&
          ['string', 'number', 'integer', 'boolean'].includes(property.type)
      )
      .map(([name, property]) => ({
        id: uuid(), // Temporary id
        name,
        type: property.type === 'boolean' ? 'boolean' : 'text',
        value: {
          formula: `get(${toFormulaStringLiteral(`current_record.${name}`)})`,
        },
      }))
  }

  getResult(service, data) {
    return this.returnsList(service)
      ? data.results
      : super.getResult(service, data)
  }

  get formComponent() {
    return PostgreSQLQueryServiceForm
  }

  getOrder() {
    return 6
  }
}
