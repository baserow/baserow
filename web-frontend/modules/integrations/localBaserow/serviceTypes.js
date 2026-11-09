import { loadApplicationBundle } from '@baserow/modules/core/utils/applicationBundles'
import { lazyComponent } from '@baserow/modules/core/utils/lazyComponent'
import {
  ServiceType,
  DataSourceServiceTypeMixin,
  WorkflowActionServiceTypeMixin,
  TriggerServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import { LocalBaserowIntegrationType } from '@baserow/modules/integrations/localBaserow/integrationTypes'
import { uuid } from '@baserow/modules/core/utils/string'

// Editor controls load together, independently of the published runtime.
const LocalBaserowCreateRowsServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowCreateRowsServiceForm
  )
)
const LocalBaserowUpsertRowServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowUpsertRowServiceForm
  )
)
const LocalBaserowUpdateRowServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowUpdateRowServiceForm
  )
)
const LocalBaserowDeleteRowServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowDeleteRowServiceForm
  )
)
const LocalBaserowAdhocHeader = lazyComponent(
  () =>
    import('@baserow/modules/integrations/localBaserow/collectionRefinementsBundle')
)
const LocalBaserowSignalTriggerServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowSignalTriggerServiceForm
  )
)
const LocalBaserowFieldsUpdatedTriggerServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowFieldsUpdatedTriggerServiceForm
  )
)
const LocalBaserowGetRowForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowGetRowForm
  )
)
const LocalBaserowListRowsForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowListRowsForm
  )
)
const LocalBaserowAggregateRowsForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesLocalBaserowAggregateRowsForm
  )
)

export class LocalBaserowTableServiceType extends ServiceType {
  get integrationType() {
    return this.app.$registry.get(
      'integration',
      LocalBaserowIntegrationType.getType()
    )
  }

  getDataSchema(service) {
    return service.schema
  }

  getContextDataSchema(service) {
    return service.context_data_schema
  }

  getSchemaProperties(service) {
    const schema = this.getDataSchema(service)
    return this.returnsList(service)
      ? schema?.items?.properties
      : schema?.properties
  }

  getSchemaProperty(service, propertyName) {
    return this.getSchemaProperties(service)?.[propertyName]
  }

  getSchemaPropertyDisplayName(service, propertyName) {
    const property = this.getSchemaProperty(service, propertyName)
    return property?.metadata?.display_name || property?.title || propertyName
  }

  /**
   * Given an array of tables, returns the supported tables for this service type.
   * By default, we return all tables, but specific service types can override this
   * method to restrict the tables that can be selected.
   * @param {Array} tables - The array of tables to filter.
   * @returns {Array} - The supported tables.
   */
  supportedTables(tables) {
    return tables
  }

  /**
   * Responsible for determining if this service is in error. It will be if the
   * integration can't be resolved to a live integration (e.g. it has been
   * trashed, or was never set) or if the `table_id` is missing.
   *
   * The integration check requires `application` to be passed so the integration
   * can be looked up in the store; callers that don't provide it (the integration
   * isn't resolvable from a service alone) simply skip that check.
   *
   * @param service - The service object.
   * @param application - The application the service's integration belongs to.
   * @returns {boolean} - If the service is valid.
   */
  getErrorMessage({ service, application }) {
    if (service !== undefined) {
      // Only flag an unresolvable integration when one is actually configured
      // (`integration_id` set). A service that was never given an integration is
      // reported by the more specific checks below (e.g. no table selected).
      // Callers must only pass `application` when the builder's integrations are
      // loaded in the store (editor mode) - see WorkflowActionServiceType.
      let integration = null
      if (application !== undefined && service.integration_id) {
        integration = this.app.$store.getters['integration/getIntegrationById'](
          application,
          service.integration_id
        )
        // A data source whose integration has been trashed keeps its
        // integration_id, but the trashed integration is no longer in the store,
        // so it can't be resolved — the data source is misconfigured.
        if (!integration) {
          return this.app.$i18n.t('serviceType.errorMisconfiguredIntegration')
        }
      }
      const inheritedError = super.getErrorMessage({ service, application })
      if (inheritedError) {
        return inheritedError
      }
      if (!service.table_id) {
        return this.app.$i18n.t('serviceType.errorNoTableSelected')
      }
      if (this.isViewUnusable(service, integration)) {
        return this.app.$i18n.t('serviceType.errorViewUnusable')
      }
    }
    return super.getErrorMessage({ service, application })
  }

  /**
   * Whether the view of the service can't be used through its integration, for
   * example because it became a personal view. The integration lists the views it
   * offers per database, so the view is unusable when its table is listed and the
   * view itself isn't. Nothing is reported when the table isn't listed, because
   * the views of that table are then unknown.
   *
   * @param service - The service object.
   * @param integration - The integration of the service, if it's resolved.
   * @returns {boolean} - If the view of the service can't be used.
   */
  isViewUnusable(service, integration) {
    if (!service.view_id || !integration) {
      return false
    }
    const database = (integration.context_data?.databases || []).find(
      ({ tables }) => tables.some(({ id }) => id === service.table_id)
    )
    if (!database) {
      return false
    }
    return !database.views.some(({ id }) => id === service.view_id)
  }

  /**
   * Responsible for returning the description of the service. This is used in
   * the UI to display a human-readable description of the service.
   *
   * @param service - The service object.
   * @param application - The application object.
   * @returns {string} - The description of the service.
   */
  getDescription(service, application) {
    const integration = this.app.$store.getters[
      'integration/getIntegrationById'
    ](application, service.integration_id)

    const databases = integration?.context_data?.databases || []

    const tableSelected = databases
      .map((database) => database.tables)
      .flat()
      .find(({ id }) => id === service.table_id)

    let description = this.name
    if (service.table_id && tableSelected) {
      description += ` - ${tableSelected.name}`
    }

    if (this.isInError({ service })) {
      description += ` - ${this.getErrorMessage({ service })}`
    }

    return description
  }

  prepareValuePath(service, path) {
    if (path.length < 1) {
      return path
    }

    const schema = this.getDataSchema(service)

    const [field, ...rest] = path
    let humanName = field

    if (schema && typeof field === 'string' && field.startsWith('field_')) {
      if (this.returnsList(service)) {
        if (schema.items?.properties?.[field]?.title) {
          humanName = schema.items.properties[field].title
        }
      } else if (schema.properties[field]?.title) {
        humanName = schema.properties[field].title
      }
    }

    return [humanName, ...rest]
  }
}

export class DataSourceLocalBaserowTableServiceType extends DataSourceServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  getIdProperty(service, record) {
    return 'id'
  }

  /**
   * Generate Table columns from the result schema shared by row-list services.
   * Aggregations use their result types, while ordinary fields retain their
   * specialized rendering and formula paths.
   */
  getDefaultCollectionFields(service) {
    return this.getCollectionFieldsForProperties(
      this.getSchemaProperties(service) || {},
      'current_record'
    )
  }

  /**
   * @param {object} properties - The schema properties of a record.
   * @param {string} recordPath - The formula path to a record.
   */
  getCollectionFieldsForProperties(properties, recordPath) {
    return Object.keys(properties)
      .filter(
        (field) =>
          field !== 'id' &&
          (properties[field].metadata?.aggregation ||
            properties[field].original_type !== 'formula') // every formula has different properties
      )
      .map((field) => {
        const type = properties[field].type
        const originalType = properties[field].metadata?.aggregation
          ? type
          : properties[field].original_type || type
        let outputType = 'text'
        let valueFormula = `get('${recordPath}.${field}')`
        if (originalType === 'boolean') {
          outputType = 'boolean'
        } else if (originalType === 'rating') {
          outputType = 'rating'
        } else if (originalType === 'url') {
          return {
            link_name: { formula: valueFormula },
            name: properties[field].title,
            id: uuid(), // Temporary id
            navigate_to_page_id: null,
            navigate_to_url: { formula: valueFormula },
            navigation_type: 'custom',
            page_parameters: [],
            target: 'blank',
            type: 'link',
          }
        } else if (originalType === 'file') {
          return {
            id: uuid(),
            name: properties[field].title,
            type: 'image',
            src: { formula: `get('${recordPath}.${field}.*.url')` },
            alt: { formula: `get('${recordPath}.${field}.*.visible_name')` },
          }
        } else if (
          originalType === 'last_modified_by' ||
          originalType === 'created_by'
        ) {
          valueFormula = `get('${recordPath}.${field}.name')`
        } else if (originalType === 'single_select') {
          valueFormula = `get('${recordPath}.${field}.value')`
        }
        if (originalType === 'multiple_collaborators') {
          valueFormula = `get('${recordPath}.${field}.*.name')`
        } else if (type === 'array') {
          valueFormula = `get('${recordPath}.${field}.*.value')`
        }
        return {
          name: properties[field].title,
          type: outputType,
          value: { formula: valueFormula },
          id: uuid(), // Temporary id
        }
      })
  }

  /**
   * Responsible for determining if this service is in error. It will be if the
   * `table_id` is missing, or if one or more filters/sortings point to a field that
   * has been trashed.
   * @param service - The service object.
   * @returns {boolean} - If the service is valid.
   */
  getErrorMessage({ service, application }) {
    if (service !== undefined) {
      const filtersInError = service.filters?.some((filter) => filter.trashed)
      if (filtersInError) {
        return this.app.$i18n.t('serviceType.errorFilterInError')
      }

      const sortingsInError = service.sortings?.some(
        (sorting) => sorting.trashed
      )
      if (sortingsInError) {
        return this.app.$i18n.t('serviceType.errorSortingInError')
      }
    }
    return super.getErrorMessage({ service, application })
  }
}

export class LocalBaserowGetRowServiceType extends DataSourceLocalBaserowTableServiceType {
  static getType() {
    return 'local_baserow_get_row'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowGetRow')
  }

  get formComponent() {
    return LocalBaserowGetRowForm
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowGetRowDescription')
  }

  get icon() {
    return 'iconoir-pin'
  }

  /**
   * A hook called prior to an update to modify the filters and
   * sortings if the `table_id` changes from one ID to another.
   * The same behavior happens in the backend, this reset is to
   * make the filter/sort components reset properly.
   */
  beforeUpdate(newValues, oldValues) {
    if (
      oldValues.table_id !== null &&
      newValues.table_id !== oldValues.table_id
    ) {
      newValues.filters = []
      newValues.sortings = []
    }
    return newValues
  }

  getOrder() {
    return 10
  }
}

export class LocalBaserowListRowsServiceType extends DataSourceLocalBaserowTableServiceType {
  static getType() {
    return 'local_baserow_list_rows'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowListRows')
  }

  get formComponent() {
    return LocalBaserowListRowsForm
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowListRowsDescription')
  }

  get icon() {
    return 'iconoir-list'
  }

  /**
   * The Local Baserow adhoc filtering, sorting and searching component.
   */
  get adhocHeaderComponent() {
    return LocalBaserowAdhocHeader
  }

  returnsList(service) {
    return true
  }

  getMaxResultLimit(service) {
    return this.app.$config.public.integrationLocalBaserowPageSizeLimit
  }

  /**
   * A hook called prior to an update to modify the filters and
   * sortings if the `table_id` changes from one ID to another.
   * The same behavior happens in the backend, this reset is to
   * make the filter/sort components reset properly.
   */
  beforeUpdate(newValues, oldValues) {
    if (
      oldValues.table_id !== null &&
      newValues.table_id !== oldValues.table_id
    ) {
      newValues.filters = []
      newValues.sortings = []
    }
    return newValues
  }

  getRecordName(service, record) {
    const schema = this.getDataSchema(service)
    if (!schema?.items?.properties) {
      return ''
    }

    // Search the primary field using the metadata in the schema
    const primaryField = Object.values(schema.items.properties).find(
      ({ metadata }) => metadata?.primary
    )

    return record[primaryField.title]
  }

  getOrder() {
    return 20
  }
}

export class LocalBaserowAggregateRowsServiceType extends DataSourceLocalBaserowTableServiceType {
  static getType() {
    return 'local_baserow_aggregate_rows'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowAggregateRows')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowAggregateRowsDescription')
  }

  get formComponent() {
    return LocalBaserowAggregateRowsForm
  }

  get icon() {
    return 'iconoir-sigma-function'
  }

  /**
   * Local Baserow aggregate rows does not currently support the distribution
   * aggregation type, this will be resolved in a future release.
   */
  get unsupportedAggregationTypes() {
    return ['distribution']
  }

  /** Aggregation formatting uses Database field and aggregation registrations. */
  async prepareResult() {
    await loadApplicationBundle(this.app, 'database')
  }

  getResult(service, data) {
    if (data && data.result !== undefined && service !== undefined) {
      const field = service.context_data.field
      const fieldType = this.app.$registry.get('field', field.type)
      const aggregationType = this.app.$registry.get(
        'viewAggregation',
        service.aggregation_type
      )
      const formattedResult = aggregationType.formatValue(data.result, {
        field,
        fieldType,
      })
      return formattedResult
    }
    return null
  }

  getErrorMessage({ service, application }) {
    if (service !== undefined) {
      if (!service.field_id) {
        return this.app.$i18n.t('serviceType.errorNoFieldSelected')
      }
      if (!service.aggregation_type) {
        return this.app.$i18n.t('serviceType.errorNoAggregationTypeSelected')
      }
      const filtersInError = service.filters.some((filter) => filter.trashed)
      if (filtersInError) {
        return this.app.$i18n.t('serviceType.errorFilterInError')
      }
    }
    return super.getErrorMessage({ service, application })
  }

  getDescription(service, application) {
    const integration = this.app.$store.getters[
      'integration/getIntegrationById'
    ](application, service.integration_id)

    const databases = integration?.context_data?.databases || []

    const tableSelected = databases
      .map((database) => database.tables)
      .flat()
      .find(({ id }) => id === service.table_id)

    if (service.table_id && tableSelected) {
      const defaultTableDescription = `${this.name} - ${tableSelected.name}`
      if (service.field_id) {
        if (service.context_data.field) {
          const fieldName = service.context_data.field.name
          return `${defaultTableDescription} - ${fieldName}`
        } else {
          return `${defaultTableDescription} - ${this.app.$i18n.t(
            'serviceType.trashedField'
          )}`
        }
      }

      return defaultTableDescription
    }

    return this.name
  }

  getOrder() {
    return 30
  }
}

export class LocalBaserowCreateRowServiceType extends WorkflowActionServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  static getType() {
    return 'local_baserow_create_row'
  }

  /**
   * The Local Baserow create row service will only work on tables which are
   * not data-synced, or are data-synced but are two-way synced.
   * @param {Array} tables - The array of tables to filter.
   * @returns {Array} - The supported tables.
   */
  supportedTables(tables) {
    return tables.filter(
      (table) => !table.is_data_sync || table.is_two_way_data_sync
    )
  }

  get icon() {
    return 'iconoir-plus'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowCreateRow')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowCreateRowDescription')
  }

  get formComponent() {
    return LocalBaserowUpsertRowServiceForm
  }
}

export class LocalBaserowUpsertRowsServiceType extends WorkflowActionServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  supportedTables(tables) {
    return tables.filter(
      (table) => !table.is_data_sync || table.is_two_way_data_sync
    )
  }

  returnsList(service) {
    return true
  }

  getErrorMessage({ service }) {
    const inherited = super.getErrorMessage({ service })
    if (inherited) {
      return inherited
    }
    if (service?.rows !== undefined && !service.rows?.formula) {
      return this.app.$i18n.t('serviceType.errorNoRowsSelected')
    }
    return null
  }

  get formComponent() {
    return LocalBaserowCreateRowsServiceForm
  }
}

export class LocalBaserowCreateRowsServiceType extends LocalBaserowUpsertRowsServiceType {
  static getType() {
    return 'local_baserow_create_rows'
  }

  get icon() {
    return 'iconoir-plus'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowCreateRows')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowCreateRowsDescription')
  }
}

export class LocalBaserowUpdateRowServiceType extends WorkflowActionServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  static getType() {
    return 'local_baserow_update_row'
  }

  get icon() {
    return 'iconoir-edit-pencil'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowUpdateRow')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowUpdateRowDescription')
  }

  /**
   * The backend service creates a row when the row ID is empty, so an update
   * without one is misconfigured.
   */
  getErrorMessage({ service, application }) {
    const inherited = super.getErrorMessage({ service, application })
    if (inherited) {
      return inherited
    }
    if (service?.row_id !== undefined && !service.row_id?.formula?.trim()) {
      return this.app.$i18n.t('serviceType.errorNoRowIdSelected')
    }
    return null
  }

  get formComponent() {
    return LocalBaserowUpdateRowServiceForm
  }
}

export class LocalBaserowUpdateRowsServiceType extends LocalBaserowUpsertRowsServiceType {
  static getType() {
    return 'local_baserow_update_rows'
  }

  get icon() {
    return 'iconoir-edit-pencil'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowUpdateRows')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowUpdateRowsDescription')
  }
}

export class LocalBaserowDeleteRowServiceType extends WorkflowActionServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  static getType() {
    return 'local_baserow_delete_row'
  }

  get icon() {
    return 'iconoir-bin'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowDeleteRow')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowDeleteRowDescription')
  }

  get formComponent() {
    return LocalBaserowDeleteRowServiceForm
  }

  /**
   * The Local Baserow delete row service will only work on tables which are
   * not data-synced, or are data-synced but are two-way synced.
   * @param {Array} tables - The array of tables to filter.
   * @returns {Array} - The supported tables.
   */
  supportedTables(tables) {
    return tables.filter(
      (table) => !table.is_data_sync || table.is_two_way_data_sync
    )
  }
}

export class LocalBaserowTableSignalTriggerServiceType extends TriggerServiceTypeMixin(
  LocalBaserowTableServiceType
) {
  /**
   * The message naming a service of this type after its table, with a
   * `{tableName}` placeholder, or null when the type has none.
   */
  get defaultNameTemplate() {
    return null
  }

  /**
   * @param {object|null} service The trigger service.
   * @param {object} formChoices What its form chooses from: the `databases`
   *   with the tables it may watch.
   * @returns {string} The name with the service's table, or the type's name
   *   while the table is unknown.
   */
  getDefaultName(service, { databases = [] } = {}) {
    const table = databases
      .flatMap((database) => database.tables)
      .find(({ id }) => id === service?.table_id)
    return table && this.defaultNameTemplate
      ? this.app.$i18n.t(this.defaultNameTemplate, { tableName: table.name })
      : this.name
  }
}

export class LocalBaserowRowsSignalTriggerServiceType extends LocalBaserowTableSignalTriggerServiceType {
  returnsList(service) {
    return true
  }

  /**
   * @param {object} service The trigger service.
   * @returns {object} The count of the event's rows and the name of their table.
   */
  getEventContextSchema(service) {
    return {
      ...super.getEventContextSchema(service),
      table: {
        type: 'string',
        title: this.app.$i18n.t('serviceType.eventTable'),
      },
    }
  }

  getErrorMessage({ service }) {
    if (service !== undefined) {
      if (!service.table_id) {
        this.app.$i18n.t('serviceType.errorNoTableSelected')
      }
    }
    return super.getErrorMessage({ service })
  }
}

export class LocalBaserowRowsCreatedTriggerServiceType extends LocalBaserowRowsSignalTriggerServiceType {
  static getType() {
    return 'local_baserow_rows_created'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowRowsCreated')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowRowsCreatedDescription')
  }

  get icon() {
    return 'iconoir-plus'
  }

  get formComponent() {
    return LocalBaserowSignalTriggerServiceForm
  }

  get defaultNameTemplate() {
    return 'serviceType.localBaserowRowsCreatedInTable'
  }
}

export class LocalBaserowRowsUpdatedTriggerServiceType extends LocalBaserowRowsSignalTriggerServiceType {
  static getType() {
    return 'local_baserow_rows_updated'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowRowsUpdated')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowRowsUpdatedDescription')
  }

  get icon() {
    return 'iconoir-edit'
  }

  get formComponent() {
    return LocalBaserowSignalTriggerServiceForm
  }

  get defaultNameTemplate() {
    return 'serviceType.localBaserowRowsUpdatedInTable'
  }
}

export class LocalBaserowRowsDeletedTriggerServiceType extends LocalBaserowRowsSignalTriggerServiceType {
  static getType() {
    return 'local_baserow_rows_deleted'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowRowsDeleted')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowRowsDeletedDescription')
  }

  get icon() {
    return 'iconoir-trash'
  }

  get formComponent() {
    return LocalBaserowSignalTriggerServiceForm
  }

  get defaultNameTemplate() {
    return 'serviceType.localBaserowRowsDeletedInTable'
  }
}

export class LocalBaserowFieldsUpdatedTriggerServiceType extends LocalBaserowRowsSignalTriggerServiceType {
  static getType() {
    return 'local_baserow_fields_updated'
  }

  get name() {
    return this.app.$i18n.t('serviceType.localBaserowFieldsUpdated')
  }

  get description() {
    return this.app.$i18n.t('serviceType.localBaserowFieldsUpdatedDescription')
  }

  get icon() {
    return 'iconoir-input-field'
  }

  get formComponent() {
    return LocalBaserowFieldsUpdatedTriggerServiceForm
  }

  getErrorMessage({ service }) {
    if (service !== undefined) {
      if (!service.table_id) {
        return this.app.$i18n.t('serviceType.errorNoTableSelected')
      }
      if (!service.field_ids || service.field_ids.length === 0) {
        return this.app.$i18n.t('serviceType.errorNoFieldsSelected')
      }
    }
    return super.getErrorMessage({ service })
  }
}
