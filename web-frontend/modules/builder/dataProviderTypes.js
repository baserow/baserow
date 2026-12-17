import _ from 'lodash'
import { computed } from 'vue'
import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import { getBrowserTimezone } from '@baserow/modules/core/utils/date'
import { getValueAtPath } from '@baserow/modules/core/utils/object'
import {
  SampleListCount,
  isPlaceholderSampleData,
} from '@baserow/modules/core/utils/samplePreview'

import { defaultValueForParameterType } from '@baserow/modules/builder/utils/params'
import {
  DATA_SCOPES,
  DEFAULT_USER_ROLE_PREFIX,
} from '@baserow/modules/builder/constants'
import {
  PAGE_PARAM_TYPE_VALIDATION_FUNCTIONS,
  QUERY_PARAM_TYPE_HANDLER_FUNCTIONS,
} from '@baserow/modules/builder/enums'
import { extractSubSchema } from '@baserow/modules/core/utils/schema'
import { handleDispatchError } from '@baserow/modules/builder/utils/error'

// Only the current page and the shared page can provide editor examples.
function findSourceForPreview(app, { page, builder }, [sourceId, ...path]) {
  // [All] and its children are schema only. Resolving '*' would project
  // every row, even when only one field is visible.
  if (path.includes('*')) {
    return {}
  }
  const sharedPage = app.$store.getters['page/getSharedPage'](builder)
  for (const owner of [page, sharedPage]) {
    const dataSource =
      owner &&
      app.$store.getters['dataSource/getPageDataSourceById'](
        owner,
        Number(sourceId)
      )
    if (dataSource) {
      return { dataSource, owner, path }
    }
  }
  return {}
}

function getResultPreview(serviceType, service, result, path) {
  const value = serviceType.getResultValue(service, result, path)
  if (
    !path.length &&
    Array.isArray(value) &&
    serviceType.returnsList(service)
  ) {
    return new SampleListCount(value.length, {
      total: result.total_count ?? result.count,
      hasMore: result.has_next_page,
    })
  }
  return value
}

export class DataSourceDataProviderType extends DataProviderType {
  constructor(...args) {
    super(...args)
    this.debouncedFetches = {}
  }

  static getType() {
    return 'data_source'
  }

  get needBackendContext() {
    return true
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.dataSource')
  }

  showDataSourceErrors(page, failedDataSources) {
    failedDataSources.forEach(({ id, error }) => {
      const fakeError = { response: { data: error } }
      const dataSource = this.app.$store.getters[
        'dataSource/getPageDataSourceById'
      ](page, id)
      const dataSourceName = dataSource?.name || `Data Source ${id}`
      handleDispatchError(
        fakeError,
        this.app,
        this.app.$i18n.t('builderToast.errorDataSourceDispatch', {
          name: dataSourceName,
        })
      )
    })
  }

  /**
   * Dispatch all the shared data sources.
   * @param {Object} applicationContext
   */
  async initOnce(applicationContext) {
    if (applicationContext.withoutLiveData) {
      return
    }
    const page = this.app.$store.getters['page/getSharedPage'](
      applicationContext.builder
    )

    const dataSources =
      this.app.$store.getters['dataSource/getPageDataSources'](page)

    const failedDataSources = await this.app.$store.dispatch(
      'dataSourceContent/fetchPageDataSourceContent',
      {
        page,
        data: DataProviderType.getAllDataSourceDispatchContext(
          this.app.$registry.getAll('builderDataProvider'),
          applicationContext
        ),
        dataSources,
        mode: applicationContext.mode,
      }
    )

    this.showDataSourceErrors(page, failedDataSources)
  }

  /**
   * Dispatch all the data source of the current page only (not the shared ones).
   * @param {Object} applicationContext
   */
  async init(applicationContext) {
    if (applicationContext.withoutLiveData) {
      return
    }
    const dataSources = this.app.$store.getters[
      'dataSource/getPageDataSources'
    ](applicationContext.page)

    // Dispatch the data sources
    const failedDataSources = await this.app.$store.dispatch(
      'dataSourceContent/fetchPageDataSourceContent',
      {
        page: applicationContext.page,
        data: DataProviderType.getAllDataSourceDispatchContext(
          this.app.$registry.getAll('builderDataProvider'),
          applicationContext
        ),
        dataSources,
        mode: applicationContext.mode,
        // Lets the page modal cancel the request when it's closed meanwhile.
        signal: applicationContext.signal,
      }
    )

    this.showDataSourceErrors(applicationContext.page, failedDataSources)
  }

  getDataSourceDispatchContext(applicationContext) {
    const { element } = applicationContext
    // If the workflow action dispatch comes from a collection element, we
    // need to pass it to the backend for validating adhoc refinements.
    if (element) {
      return { element: element.id }
    }
    return null
  }

  getDataChunk(applicationContext, [dataSourceId, ...rest]) {
    const pages = [
      applicationContext.page,
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
    ]

    const dataSource = this.app.$store.getters[
      'dataSource/getPagesDataSourceById'
    ](pages, parseInt(dataSourceId))

    const content = this.getDataSourceContent(applicationContext, dataSource)

    let preparedPath

    if (!content) {
      return null
    }

    const serviceType = this.app.$registry.get('service', dataSource.type)

    if (serviceType.returnsList(dataSource)) {
      // if it returns a list let's consume the next path token which is the row
      if (rest.length >= 2) {
        const [row, ...afterRow] = rest
        preparedPath = [
          row,
          ...serviceType.prepareValuePath(dataSource, afterRow),
        ]
      } else {
        preparedPath = rest
      }
    } else {
      preparedPath = serviceType.prepareValuePath(dataSource, rest)
    }

    return getValueAtPath(content, preparedPath)
  }

  getSampleValue(applicationContext, sourcePath) {
    const { dataSource, owner, path } = findSourceForPreview(
      this.app,
      applicationContext,
      sourcePath
    )
    if (!dataSource?.type) {
      return undefined
    }
    // The editor displays dispatched content, even if a more recent test
    // returned something different. A failed dispatch stores null here.
    const result =
      this.app.$store.getters['dataSourceContent/getDataSourceContents'](owner)[
        dataSource.id
      ]
    if (result == null) {
      return undefined
    }
    const serviceType = this.app.$registry.get('service', dataSource.type)
    return getResultPreview(serviceType, dataSource, result, path)
  }

  getDataSourceContent(applicationContext, dataSource) {
    if (!dataSource?.type) {
      return null
    }

    const page = this.app.$store.getters['page/getById'](
      applicationContext.builder,
      dataSource.page_id
    )

    const dataSourceContents =
      this.app.$store.getters['dataSourceContent/getDataSourceContents'](page)

    const serviceType = this.app.$registry.get('service', dataSource.type)

    if (serviceType.returnsList(dataSource)) {
      return dataSourceContents[dataSource.id]?.results
    } else {
      return dataSourceContents[dataSource.id]
    }
  }

  getDataSourceSchema(dataSource) {
    if (dataSource?.type) {
      const serviceType = this.app.$registry.get('service', dataSource.type)
      return serviceType.getDataSchema(dataSource)
    }
    return null
  }

  getDataContent(applicationContext) {
    const pages = [
      applicationContext.page,
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
    ]

    const dataSources =
      this.app.$store.getters['dataSource/getPagesDataSources'](pages)

    return Object.fromEntries(
      dataSources.map((dataSource) => {
        return [
          dataSource.id,
          this.getDataSourceContent(applicationContext, dataSource),
        ]
      })
    )
  }

  getDataSchema(applicationContext) {
    const pages = [
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
      applicationContext.page,
    ]

    const allDataSources =
      this.app.$store.getters['dataSource/getPagesDataSources'](pages)

    // If we have a data source id in the application context we keep data sources
    // until this one because we can't use the ones after
    const dataSources = applicationContext.dataSource?.id
      ? _.takeWhile(
          allDataSources,
          ({ id }) => id !== applicationContext.dataSource.id
        )
      : allDataSources

    const result = Object.fromEntries(
      dataSources
        .map((dataSource, index) => {
          const dsSchema = this.getDataSourceSchema(dataSource)
          if (dsSchema) {
            // We don't use the schema directly as it comes from the store and can't
            // be mutated
            return [dataSource.id, { ...dsSchema, order: index }]
          }
          return [dataSource.id, null]
        })
        .filter(([, schema]) => schema)
    )

    return { type: 'object', properties: result }
  }

  getPathTitle(applicationContext, pathParts) {
    if (pathParts.length === 2) {
      const dataSourceId = parseInt(pathParts[1])
      const pages = [
        applicationContext.page,
        this.app.$store.getters['page/getSharedPage'](
          applicationContext.builder
        ),
      ]
      const dataSource = this.app.$store.getters[
        'dataSource/getPagesDataSourceById'
      ](pages, dataSourceId)

      if (dataSource) {
        return dataSource.name
      }

      return `data_source_${dataSourceId}`
    }
    return super.getPathTitle(applicationContext, pathParts)
  }

  getSourceIcon(applicationContext, identifier) {
    const pages = [
      applicationContext.page,
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
    ]
    const dataSource = this.app.$store.getters[
      'dataSource/getPagesDataSourceById'
    ](pages, parseInt(identifier))
    if (!dataSource?.type) {
      return null
    }
    return this.app.$registry.get('service', dataSource.type).icon || null
  }
}

export class DataSourceContextDataProviderType extends DataProviderType {
  static getType() {
    return 'data_source_context'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.dataSourceContext')
  }

  getSampleValue(applicationContext, sourcePath) {
    const { dataSource, path } = findSourceForPreview(
      this.app,
      applicationContext,
      sourcePath
    )
    if (dataSource?.context_data == null) {
      return undefined
    }
    return path.length
      ? _.get(dataSource.context_data, path)
      : dataSource.context_data
  }

  getDataChunk(applicationContext, path) {
    const [dataSourceId, ...rest] = path

    const pages = [
      applicationContext.page,
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
    ]

    const dataSource = this.app.$store.getters[
      'dataSource/getPagesDataSourceById'
    ](pages, parseInt(dataSourceId))

    return getValueAtPath(dataSource.context_data, rest.join('.'))
  }

  getDataContent(applicationContext) {
    const pages = [
      applicationContext.page,
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
    ]

    const dataSources =
      this.app.$store.getters['dataSource/getPagesDataSources'](pages)

    return Object.fromEntries(
      dataSources.map((dataSource) => [dataSource.id, dataSource.context_data])
    )
  }

  getDataSchema(applicationContext) {
    const pages = [
      this.app.$store.getters['page/getSharedPage'](applicationContext.builder),
      applicationContext.page,
    ]

    const dataSources =
      this.app.$store.getters['dataSource/getPagesDataSources'](pages)

    const contextDataSchema = Object.fromEntries(
      dataSources
        .filter((dataSource) => dataSource?.type)
        .map((dataSource, index) => {
          const dsSchema = this.app.$registry
            .get('service', dataSource.type)
            .getContextDataSchema(dataSource)

          if (dsSchema) {
            return [dataSource.id, { ...dsSchema, order: index }]
          }
          return [dataSource.id, null]
        })
        .filter(([, schema]) => schema)
    )

    return { type: 'object', properties: contextDataSchema }
  }

  getPathTitle(applicationContext, pathParts) {
    if (pathParts.length === 2) {
      const pages = [
        applicationContext.page,
        this.app.$store.getters['page/getSharedPage'](
          applicationContext.builder
        ),
      ]
      const dataSourceId = parseInt(pathParts[1])
      return (
        this.app.$store.getters['dataSource/getPagesDataSourceById'](
          pages,
          dataSourceId
        )?.name || `data_source_context_${dataSourceId}`
      )
    }
    return super.getPathTitle(applicationContext, pathParts)
  }
}

export class PageParameterDataProviderType extends DataProviderType {
  static getType() {
    return 'page_parameter'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.pageParameter')
  }

  getSampleValue(applicationContext, [name]) {
    const parameters = this.getDataContent(applicationContext)
    return parameters?.[name]
  }

  async init(applicationContext) {
    const { page, mode, pageParamsValue } = applicationContext
    const pageParams = [...page.path_params, ...page.query_params]

    // Read parameters value from the application context
    const queryParamNames = page.query_params.map((p) => p.name)
    if (mode === 'editing') {
      // Generate fake values for the parameters
      await Promise.all(
        pageParams.map(({ name, type }) => {
          const isQuery = queryParamNames.includes(name)
          return this.app.$store.dispatch('pageParameter/setParameter', {
            page,
            name,
            value: isQuery ? null : defaultValueForParameterType(type),
          })
        })
      )
    } else {
      await Promise.all(
        pageParams.map(({ name, type }) => {
          const validators = queryParamNames.includes(name)
            ? QUERY_PARAM_TYPE_HANDLER_FUNCTIONS
            : PAGE_PARAM_TYPE_VALIDATION_FUNCTIONS
          let value
          try {
            value = validators[type](pageParamsValue[name])
          } catch {
            // Skip setting the parameter if the user-provided value
            // doesn't pass our parameter `type` validation.
            return null
          }
          return this.app.$store.dispatch('pageParameter/setParameter', {
            page,
            name,
            value,
          })
        })
      )
    }
  }

  getDataChunk(applicationContext, path) {
    const content = this.getDataContent(applicationContext)
    return getValueAtPath(content, path.join('.'))
  }

  getDataSourceDispatchContext(applicationContext) {
    return this.getDataContent(applicationContext)
  }

  getDataContent(applicationContext) {
    if (!applicationContext.page) {
      // It's probably called at application level
      return null
    }
    return this.app.$store.getters['pageParameter/getParameters'](
      applicationContext.page
    )
  }

  getDataSchema(applicationContext) {
    const page = applicationContext.page
    const toJSONType = { text: 'string', numeric: 'number' }
    const mergedParams = [
      ...(page?.path_params || []),
      ...(page?.query_params || []),
    ]

    return {
      type: 'object',
      properties: Object.fromEntries(
        mergedParams.map(({ name, type }) => [
          name,
          {
            title: name,
            type: toJSONType[type],
          },
        ])
      ),
    }
  }
}

export class CurrentRecordDataProviderType extends DataProviderType {
  static getType() {
    return 'current_record'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.currentRecord')
  }

  get chipSourceName() {
    return this.app.$i18n.t('currentRecordDataProviderType.chipSourceName')
  }

  get chipSourceIcon() {
    return 'iconoir-repeat'
  }

  get indexKey() {
    // Prevent collision with user data
    return '__idx__'
  }

  get needBackendContext() {
    return true
  }

  getActionDispatchContext(applicationContext) {
    return {
      record_id: applicationContext.recordId,
      index_path: applicationContext.recordIndexPath,
    }
  }

  getDataChunk(applicationContext, path) {
    const { element, recordIndexPath = [0] } = applicationContext

    const elementType = this.app.$registry.get('element', element.type)

    // Special case for the index
    if (path.length === 1 && path[0] === this.indexKey) {
      return recordIndexPath.at(-1)
    }

    return elementType.getElementCurrentContent(applicationContext, path)
  }

  getDataSourceSchema(dataSource) {
    if (dataSource?.type) {
      const serviceType = this.app.$registry.get('service', dataSource.type)
      return serviceType.getDataSchema(dataSource)
    }
    return null
  }

  /**
   * Given a data source's schema, is responsible for returning the properties.
   * Depending on the schema's `type`, it will be in different places.
   * @param {object} schema - the data source's schema.
   * @returns {object} - the schema's properties.
   */
  getDataSourceSchemaProperties(schema) {
    return schema.type === 'array'
      ? schema?.items?.properties
      : schema.properties
  }

  /**
   * The data scope independently controls whether the target collection supplies
   * its own data_source_id and whether its schema_property is followed. A property
   * selector includes the target to find its data source, but must not follow the
   * schema property that the user is still choosing.
   */
  getDataSourceAndSchemaPath(
    builder,
    page,
    element,
    dataScope = DATA_SCOPES.EXCLUDE_TARGET_SUBTREE
  ) {
    const pages = [
      page,
      this.app.$store.getters['page/getSharedPage'](builder),
    ].filter(Boolean)

    const elementType = this.app.$registry.get('element', element.type)

    // Find the first collection ancestor with a `data_source`. If we
    // find one, this is what we'll use to generate the schema.
    const collectionAncestors = elementType.getCollectionAncestry({
      page,
      element,
      dataScope,
    })

    if (collectionAncestors.length === 0) {
      // No collection ancestor with a valid data_source_id we can break now.
      return [null, null]
    }

    const firstCollectionElement = collectionAncestors[0]
    const dataSourceId = firstCollectionElement.data_source_id

    const dataSource = this.app.$store.getters[
      'dataSource/getPagesDataSourceById'
    ](pages, dataSourceId)

    // A blank property on an inner collection must not silently expose the
    // outer row. While choosing a property, the parent schema is intentional.
    const selectingProperty = (ancestor) =>
      ancestor.id === element.id && !dataScope.includeTargetSchemaProperties
    if (
      !dataSource?.type ||
      collectionAncestors
        .slice(1)
        .some(
          (ancestor) =>
            !selectingProperty(ancestor) && !ancestor.schema_property
        ) ||
      (!selectingProperty(firstCollectionElement) &&
        !firstCollectionElement.schema_property &&
        !this.app.$registry
          .get('service', dataSource.type)
          .returnsList(dataSource))
    ) {
      return [null, null, firstCollectionElement]
    }

    const schemaProperties = collectionAncestors
      .filter(
        (ancestor) => ancestor.schema_property && !selectingProperty(ancestor)
      )
      .map(({ schema_property: schemaProperty }) => schemaProperty)

    return [dataSource, schemaProperties, firstCollectionElement]
  }

  getSampleValue({ builder, page, element, dataScope, recordIndexPath }, path) {
    if (!element || path.includes('*')) {
      return undefined
    }
    const [source, properties, collection] = this.getDataSourceAndSchemaPath(
      builder,
      page,
      element,
      dataScope
    )
    if (!source?.type) {
      return undefined
    }

    // Only the collection's own content reflects its active filters and sort.
    const content =
      this.app.$store.getters['elementContent/getElementContent'](collection)
    const service = this.app.$registry.get('service', source.type)
    const isList = service.returnsList(source)
    const result = isList ? { results: content } : content
    const rowPath = []
    let depth = 0
    if (isList) {
      rowPath.push(recordIndexPath?.[depth++] ?? 0)
    }
    for (const property of properties) {
      rowPath.push(property, recordIndexPath?.[depth++] ?? 0)
    }
    if (path.length === 1 && path[0] === this.indexKey) {
      // No index is available for an empty or unloaded row.
      const row = service.getResultValue(source, result, rowPath)
      return row == null ? undefined : rowPath.at(-1)
    }
    return service.getResultValue(source, result, [...rowPath, ...path])
  }

  // The source can still exist after a nested list property was removed or
  // changed type. The property picker deliberately stops at its parent.
  getRecordSchema(dataSource, schemaProperties) {
    let schema = this.getDataSourceSchema(dataSource)
    if (!schema) return null
    for (const property of schemaProperties) {
      schema = extractSubSchema(schema, [property])
      if (schema?.type !== 'array') return null
    }
    return schema
  }

  getDataSchema(applicationContext) {
    const { builder, page, element, dataScope } = applicationContext

    const [dataSource, schemaProperties] = this.getDataSourceAndSchemaPath(
      builder,
      page,
      element,
      dataScope
    )

    const subSchema = this.getRecordSchema(dataSource, schemaProperties)

    if (subSchema === null) {
      return null
    }

    // Here we add the index property schema
    const properties = {
      [this.indexKey]: {
        type: 'number',
        title: this.app.$i18n.t('currentRecordDataProviderType.index'),
        sortable: false,
        filterable: false,
        searchable: false,
      },
      ...this.getDataSourceSchemaProperties(subSchema),
    }

    return { type: 'object', properties }
  }

  getPathTitle(applicationContext, pathParts) {
    if (pathParts.length === 1) {
      const { builder, page, element, dataScope } = applicationContext

      const [dataSource, schemaProperties] = this.getDataSourceAndSchemaPath(
        builder,
        page,
        element,
        dataScope
      )

      // We have no data source. Let's just return the part.
      if (!dataSource) {
        return pathParts[0]
      }

      // If we have at least an ancestor with a schema property,
      // we'll find the title using this property.
      if (schemaProperties.length > 0) {
        const schemaField = this.getRecordSchema(dataSource, schemaProperties)

        if (schemaField === null) {
          // The dataSource has probably changed and the schemaProperties are
          // not valid anymore.
          return pathParts[0]
        }

        let prefixName = dataSource.name
        // Only Local/Remote Baserow table schemas will have `original_type`,
        // which is the `FieldType`. If we find it, we can use it to display
        // what kind of field type was used.
        if (schemaField.original_type) {
          const fieldType = this.app.$registry.get(
            'field',
            schemaField.original_type
          )
          prefixName = fieldType.getName()
        }
        const propertyTitle = schemaField.title
        return this.app.$i18n.t(
          'currentRecordDataProviderType.schemaProperty',
          {
            prefixName,
            schemaProperty: propertyTitle,
          }
        )
      }

      return this.app.$i18n.t('currentRecordDataProviderType.firstPartName', {
        name: dataSource.name,
      })
    }

    return super.getPathTitle(applicationContext, pathParts)
  }
}

export class FormDataProviderType extends DataProviderType {
  /**
   * The editor compares complete namespace segments: Repeat 1 isn't an
   * ancestor of Repeat 10. Keep runtime value lookup and dispatch unchanged.
   */
  getInaccessibleRepeat(target, input) {
    const namespace = this.app.$store.getters['element/getElementNamespacePath']
    const targetPath = namespace(target)
    return namespace(input).find((id, i) => targetPath[i] !== id)
  }

  /**
   * Validates that a form input is available to the formula's element: it must
   * be in the element's namespace path and comply with its data scope (see
   * `formElementsInNamespacePath`).
   */
  isValid(pathParts, applicationContext) {
    if (!applicationContext?.element) {
      return super.isValid(pathParts)
    }

    const [elementId] = pathParts
    return this.formElementsInNamespacePath(
      applicationContext,
      applicationContext.element
    ).some(
      (element) =>
        String(element.id) === elementId &&
        !this.getInaccessibleRepeat(applicationContext.element, element)
    )
  }

  static getType() {
    return 'form_data'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.formData')
  }

  getActionDispatchContext(applicationContext) {
    const { page } = applicationContext
    const dataContent = this.getDataContent(applicationContext)

    const files = {}

    const updatedValue = Object.fromEntries(
      Object.entries(dataContent)
        .filter(([elementId, value]) => {
          const element = this.app.$store.getters['element/getElementById'](
            page,
            elementId
          )
          const elementType = this.app.$registry.get('element', element.type)
          return !elementType.isDeactivated({
            workspace: applicationContext.workspace,
          })
        })
        .map(([elementId, value]) => {
          const element = this.app.$store.getters['element/getElementById'](
            page,
            elementId
          )
          const elementType = this.app.$registry.get('element', element.type)

          return [
            elementId,
            elementType.beforeActionDispatchContext(element, value, files),
          ]
        })
    )

    return [updatedValue, files]
  }

  /**
   * Responsible for filtering down an array of page elements to only those that
   * are form elements, and are in the same 'element namespace path' as one another.
   * For example:
   *
   * - HeadingRoot (path=[])
   *     * Can access `InputRoot`
   *     * Can access `InputContainer`
   * - InputRoot (path=[])
   * - FormContainer (path=[])
   *     - InputContainer (path=[])
   * - RepeatA (path=[])
   *     - InputOuter (path=[RepeatA.id])
   *     - HeadingOuter (path=[RepeatA.id])
   *         * Can access `InputOuter`
   *         * Can access `InputRoot`
   *         * Can access `InputContainer`
   *     - RepeatB (path=[RepeatA.id])
   *        - InputInner (path=[RepeatA.id, RepeatB.id])
   *        - HeadingInner (path=[RepeatA.id, RepeatB.id])
   *            * Can access `InputInner`
   *            * Can access `InputOuter`
   *            * Can access `InputRoot`
   *            * Can access `InputContainer`
   *
   * When the `dataScope` has `onlyPrecedingFormData`, only the form elements
   * placed before the target in page order are kept, never the target or a
   * later one. Nothing is returned when the page is shared (a header or footer
   * form element stores its value on the shared page, which the page being
   * shown does not read) or when the target is not on the page.
   *
   * @param {Object} applicationContext - The application context object. Its
   *   `dataScope` controls whether the target subtree is available and whether
   *   only the form elements placed before the target are.
   * @param {Object} targetElement - The target element object.
   * @returns {Array} The filtered array of form elements in the same namespace as the target.
   */
  formElementsInNamespacePath(applicationContext, targetElement) {
    const { page, dataScope = DATA_SCOPES.INCLUDE_TARGET_ELEMENT } =
      applicationContext

    if (dataScope.onlyPrecedingFormData && page.shared) {
      return []
    }

    const targetNamespacePath =
      this.app.$store.getters['element/getElementNamespacePath'](
        targetElement
      ).join('.')

    let elements = this.app.$store.getters['element/getElementsOrdered'](page)
    if (dataScope.onlyPrecedingFormData) {
      // A form element's own formulas read only the form elements placed
      // before it, so two of them can never read each other.
      const targetIndex = elements.findIndex(
        ({ id }) => id === targetElement.id
      )
      elements = targetIndex === -1 ? [] : elements.slice(0, targetIndex)
    }
    // A scope that excludes the target subtree is used when evaluating a
    // dependency that must exist before the target element is rendered. Normal
    // formulas, including a form container's submit event, retain access to the
    // target's inputs.
    const unavailableElementIds = new Set(
      !dataScope.includeTargetDescendants
        ? [
            targetElement.id,
            ...this.app.$store.getters['element/getDescendants'](
              page,
              targetElement
            ).map(({ id }) => id),
          ]
        : []
    )
    return elements.filter((element) => {
      const elementType = this.app.$registry.get('element', element.type)
      if (!elementType.isFormElement) {
        // We only want to find accessible *form elements*.
        return false
      }
      const elementNamespacePath =
        this.app.$store.getters['element/getElementNamespacePath'](
          element
        ).join('.')

      return (
        targetNamespacePath.startsWith(elementNamespacePath) &&
        !unavailableElementIds.has(element.id)
      )
    })
  }

  getDataChunk(applicationContext, path) {
    const content = this.getDataContent(applicationContext)
    return getValueAtPath(content, path.join('.'))
  }

  getSampleValue(applicationContext, [elementId, ...path]) {
    const { page } = applicationContext
    const element = this.app.$store.getters['element/getElementById'](
      page,
      elementId
    )
    if (!element || element.input_type === 'password' || path.includes('*')) {
      return undefined
    }
    const elementType = this.app.$registry.get('element', element.type)
    const namespace = this.app.$store.getters['element/getElementNamespacePath']
    const inputPath = namespace(element)
    if (
      !elementType.isFormElement ||
      this.getInaccessibleRepeat(applicationContext.element, element)
    ) {
      return undefined
    }
    const recordIndexPath = inputPath.map(
      (_, i) => applicationContext.recordIndexPath?.[i] ?? 0
    )
    const uniqueId = elementType.uniqueElementId({
      element,
      applicationContext: { ...applicationContext, recordIndexPath },
    })
    const { value } = this.app.$store.getters['formData/getElementFormEntry'](
      page,
      uniqueId
    )
    return path.length ? _.get(value, path) : value
  }

  getDataContent(applicationContext) {
    const { element: targetElement } = applicationContext
    const formData = this.app.$store.getters['formData/getFormData'](
      applicationContext.page
    )

    const accessibleFormElements = this.formElementsInNamespacePath(
      applicationContext,
      targetElement
    )

    return Object.fromEntries(
      accessibleFormElements.map((element) => {
        const uniqueElementId = this.app.$registry
          .get('element', element.type)
          .uniqueElementId({ element, applicationContext })

        const formEntry = getValueAtPath(formData, uniqueElementId)
        return [element.id, formEntry?.value]
      })
    )
  }

  // Resolving a dynamic label could read form values, including passwords.
  // Use only literal text for both searchable names and saved references.
  getInputName(input) {
    const { formula, mode } = input.label || input.placeholder || {}
    const literal = formula?.trim().match(/^(['"])((?:\\.|(?!\1)[^\\])*)\1$/s)
    const name =
      mode === 'raw' ? formula : literal?.[2].replace(/\\(['"\\])/g, '$1')
    return name?.trim() || this.app.$registry.get('element', input.type).name
  }

  getDataSchema(applicationContext) {
    const { page, element: targetElement } = applicationContext
    const accessibleFormElements = this.formElementsInNamespacePath(
      applicationContext,
      targetElement
    ).filter((element) => !this.getInaccessibleRepeat(targetElement, element))
    const positions = new Map(
      this.app.$store.getters['element/getElementsOrdered'](page).map(
        ({ id }, index) => [id, index + 1]
      )
    )
    return {
      type: 'object',
      properties: Object.fromEntries(
        accessibleFormElements.map((element) => {
          const elementType = this.app.$registry.get('element', element.type)
          const name = this.getInputName(element)
          return [
            element.id,
            {
              title: name,
              order: positions.get(element.id),
              ...elementType.getDataSchema(element, applicationContext),
            },
          ]
        })
      ),
    }
  }

  getPathTitle(applicationContext, pathParts) {
    if (pathParts.length === 2) {
      const elementId = parseInt(pathParts[1], 10)

      const element = this.app.$store.getters['element/getElementById'](
        applicationContext.page,
        parseInt(elementId)
      )
      if (!element) {
        return this.app.$i18n.t('formDataProviderType.nodeMissing')
      }
      // An element that exists is named as the data explorer names it, also
      // when the formula can't read it, like a form element placed after the
      // target: the reference is invalid and its name helps to find it.
      return this.getInputName(element)
    }

    return super.getPathTitle(applicationContext, pathParts)
  }
}

export class PreviousActionDataProviderType extends DataProviderType {
  // A test result can contain thousands of anonymized rows. Check a bounded
  // prefix once per sample and share the reactive verdict across visible fields.
  placeholderChecks = new WeakMap()

  isPlaceholder(sample, isList) {
    if (!this.placeholderChecks.has(sample)) {
      this.placeholderChecks.set(
        sample,
        computed(() =>
          isPlaceholderSampleData(
            isList ? sample.data.results : sample.data,
            64
          )
        )
      )
    }
    return this.placeholderChecks.get(sample).value
  }

  static getType() {
    return 'previous_action'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.previousAction')
  }

  get needBackendContext() {
    return true
  }

  getActionDispatchContext(applicationContext) {
    return {
      ...this.getDataContent(applicationContext),
      current_dispatch_id: applicationContext.currentDispatchId,
    }
  }

  getDataChunk(applicationContext, path) {
    const content = this.getDataContent(applicationContext)

    const [workflowActionId, ...rest] = path

    const workflowAction = this.app.$store.getters[
      'builderWorkflowAction/getWorkflowActionById'
    ](applicationContext.page, parseInt(workflowActionId))

    const actionType = this.app.$registry.get(
      'workflowAction',
      workflowAction.type
    )

    if (!content[workflowActionId]) {
      return null
    }

    let dispatchResult = content[workflowActionId]
    let preparedPath
    if (actionType.returnsList(workflowAction)) {
      dispatchResult = dispatchResult.results
      if (rest.length >= 2) {
        const [row, ...afterRow] = rest
        preparedPath = [
          row,
          ...actionType.prepareValuePath(workflowAction, afterRow),
        ]
      } else {
        preparedPath = rest
      }
    } else {
      preparedPath = actionType.prepareValuePath(workflowAction, rest)
    }

    return getValueAtPath(dispatchResult, preparedPath)
  }

  getPreviousActions({ page, element, workflowAction }) {
    if (!workflowAction) return []
    return this.app.$store.getters[
      'builderWorkflowAction/getElementPreviousWorkflowActions'
    ](page, element.id, workflowAction)
  }

  getNodes(applicationContext) {
    const group = super.getNodes(applicationContext)
    const nodes = new Map(group.nodes.map((node) => [node.identifier, node]))
    const hint = this.app.$i18n.t('dataProviderType.requiresTesting')
    for (const action of this.getPreviousActions(applicationContext)) {
      const node = nodes.get(String(action.id))
      if (node) {
        // Evaluate sample availability only for a visible action with no preview.
        node.sampleLabel = this.app.$i18n.t('dataProviderType.testExample')
        node.getMissingSampleHint = () =>
          this.getActionSample(action) ? null : hint
      } else if (action.service && action.type) {
        const type = this.app.$registry.get('workflowAction', action.type)
        if (type.requiresTestForSchema) {
          // A hint does not introduce a reference before a schema exists.
          group.nodes.push({
            identifier: `hint_${action.id}`,
            name: type.label,
            icon: type.icon,
            hintOnly: true,
            hint,
          })
        }
      }
    }
    return group
  }

  getActionSample(action) {
    if (!action?.service) {
      return undefined
    }
    const { serviceType, returnsData } = this.app.$registry.get(
      'workflowAction',
      action.type
    )
    if (returnsData === false) return undefined
    const isList = serviceType.returnsList(action.service)
    const sample = serviceType.getSampleData(action.service)
    if (
      sample?.data == null ||
      sample._error !== undefined ||
      sample.status >= 400 ||
      (['http_request', 'start_workflow'].includes(action.type) &&
        sample.data.status_code >= 400) ||
      (isList && !Array.isArray(sample.data.results))
    ) {
      return undefined
    }
    const placeholder = this.isPlaceholder(sample, isList)
    if (placeholder) return undefined
    return {
      serviceType,
      service: action.service,
      data: sample.data,
      inconclusive: placeholder === undefined,
    }
  }

  getSampleValue(applicationContext, [actionId, ...path]) {
    if (path.includes('*')) return undefined
    const action = this.getPreviousActions(applicationContext).find(
      ({ id }) => id === Number(actionId)
    )
    const sample = this.getActionSample(action)
    if (!sample) return undefined
    const { serviceType, service, data, inconclusive } = sample
    const value = getResultPreview(serviceType, service, data, path)
    // A wide sample may have real values beyond the inspected prefix. Show
    // a requested scalar only if it cannot be a sanitized placeholder.
    if (
      inconclusive &&
      (typeof value === 'object' || isPlaceholderSampleData(value))
    ) {
      return undefined
    }
    return value
  }

  getWorkflowActionSchema(workflowAction) {
    if (workflowAction?.type) {
      const actionType = this.app.$registry.get(
        'workflowAction',
        workflowAction.type
      )
      if (actionType.returnsData === false) return null
      return actionType.getDataSchema(workflowAction)
    }
    return null
  }

  getDataContent(applicationContext) {
    return applicationContext.previousActionResults
  }

  getDataSchema(applicationContext) {
    const previousActionSchema = _.chain(
      this.getPreviousActions(applicationContext)
    )
      // Retrieve the associated schema for each action
      .map((workflowAction) => [
        workflowAction,
        this.getWorkflowActionSchema(workflowAction),
      ])
      // Remove actions without schema
      .filter(([_, schema]) => schema)
      // Add an index number to the schema title for each workflow action of
      // the same type.
      // For example if we have 2 update and create row actions we want their
      // titles to be: [Update row,  Create row, Update row 2, Create row 2]
      .groupBy('0.type')
      .flatMap((workflowActions) =>
        workflowActions.map(([workflowAction, schema], index) => [
          workflowAction.id,
          { ...schema, title: `${schema.title} ${index ? index + 1 : ''}` },
        ])
      )
      // Create the schema object
      .fromPairs()
      .value()
    return { type: 'object', properties: previousActionSchema }
  }

  getPathTitle(applicationContext, pathParts) {
    if (pathParts.length === 2) {
      const page = applicationContext?.page
      const workflowActionId = parseInt(pathParts[1])

      const action = this.app.$store.getters[
        'builderWorkflowAction/getWorkflowActionById'
      ](page, workflowActionId)

      if (!action) {
        return `action_${workflowActionId}`
      }
    }
    return super.getPathTitle(applicationContext, pathParts)
  }
}

export class UserDataProviderType extends DataProviderType {
  static getType() {
    return 'user'
  }

  get name() {
    return this.app.$i18n.t('dataProviderType.user')
  }

  getSampleValue(applicationContext, path) {
    // The preview user's stored record includes fields that aren't offered
    // as expression data.
    const [field] = path
    if (
      path.length !== 1 ||
      !Object.hasOwn(this.getDataSchema(applicationContext).properties, field)
    ) {
      return undefined
    }
    return this.getDataContent(applicationContext)[field]
  }

  getDataSourceDispatchContext(applicationContext) {
    const { is_authenticated: isAuthenticated, id } =
      this.getDataContent(applicationContext)

    const timezone = getBrowserTimezone()

    if (isAuthenticated) {
      return {
        id,
        timezone,
      }
    } else {
      return {
        id: null,
        timezone,
      }
    }
  }

  getDataChunk(applicationContext, path) {
    const content = this.getDataContent(applicationContext)
    return getValueAtPath(content, path.join('.'))
  }

  getDataContent({ builder }) {
    const loggedUser =
      this.app.$store.getters['userSourceUser/getUser'](builder)

    const context = {
      is_authenticated:
        this.app.$store.getters['userSourceUser/isAuthenticated'](builder),
      ...loggedUser,
    }

    if (context.role?.startsWith(DEFAULT_USER_ROLE_PREFIX)) {
      const userSource = this.app.$store.getters[
        'userSource/getUserSourceByUId'
      ](builder, loggedUser.user_source_uid)

      if (userSource) {
        context.role = this.app.$i18n.t('visibilityForm.rolesAllMembersOf', {
          name: userSource.name,
        })
      }
    }

    return context
  }

  getDataSchema(applicationContext) {
    return {
      type: 'object',
      properties: {
        is_authenticated: {
          title: this.app.$i18n.t('userDataProviderType.isAuthenticated'),
          type: 'boolean',
        },
        id: {
          type: 'number',
          title: this.app.$i18n.t('userDataProviderType.id'),
        },
        email: {
          type: 'string',
          title: this.app.$i18n.t('userDataProviderType.email'),
        },
        username: {
          type: 'string',
          title: this.app.$i18n.t('userDataProviderType.username'),
        },
        role: {
          type: 'string',
          title: this.app.$i18n.t('userDataProviderType.role'),
        },
      },
    }
  }
}
