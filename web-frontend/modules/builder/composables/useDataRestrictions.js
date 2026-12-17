import { computed, inject, unref } from 'vue'
import {
  CurrentRecordDataProviderType,
  DataSourceDataProviderType,
  FormDataProviderType,
  PageParameterDataProviderType,
  PreviousActionDataProviderType,
} from '@baserow/modules/builder/dataProviderTypes'

/**
 * The editor needs the same explanation in two places. Chips and validation
 * look up just their path. Only an open explorer asks for the complete list.
 * Only a collection binding needs its schema. Neither call reads samples.
 */
export function useDataRestrictions(inheritedContext, props) {
  const { $store, $registry, $i18n } = useNuxtApp()
  const currentPage = inject('currentPage', null)
  const filterForm = inject('serviceFilterForm', null)
  const editingName = inject('editingDataSourceName', null)
  const showDataSourceOrder = inject('showDataSourceOrder', null)
  const sourceType = DataSourceDataProviderType.getType()
  const formType = FormDataProviderType.getType()
  const parameterType = PageParameterDataProviderType.getType()
  const recordType = CurrentRecordDataProviderType.getType()
  const actionType = PreviousActionDataProviderType.getType()
  const activePage = computed(
    () => unref(currentPage) || inheritedContext.value.page
  )
  const pages = computed(() => {
    const shared = $store.getters['page/getSharedPage'](
      inheritedContext.value.builder
    )
    return [...new Set([shared, activePage.value].filter(Boolean))]
  })

  // A new source has no id yet, and its modal can inherit an element.
  const inDataSource = computed(
    () => !!(editingName || inheritedContext.value.dataSource)
  )

  // The side panel stays mounted when the selected element moves between
  // the active page and its header or footer. A source modal owns its page.
  const applicationContext = computed(() => {
    const context = inheritedContext.value
    const ownerId = context.element?.page_id
    if (inDataSource.value || !ownerId || ownerId === context.page?.id) {
      return context
    }
    const page = pages.value.find(({ id }) => id === ownerId)
    return page ? { ...context, page } : context
  })

  const sourceName = computed(
    () => unref(editingName) || applicationContext.value.dataSource?.name
  )
  const inOptionSuffix = computed(
    () => applicationContext.value.expressionLocation === 'optionSuffix'
  )
  const positions = computed(
    () =>
      new Map(
        $store.getters['element/getElementsOrdered'](
          applicationContext.value.page
        ).map(({ id }, i) => [id, i])
      )
  )
  const visibilityTargets = computed(() => {
    const { page, element } = applicationContext.value
    const descendants = $store.getters['element/getDescendants'](page, element)
    return new Set([element.id, ...descendants.map(({ id }) => id)])
  })

  // Order in the store reflects moves immediately, before the server replies.
  // Shared sources run first. A shared owner's page is not the active page.
  const sources = computed(() => {
    const index = new Map()
    for (const owner of pages.value) {
      for (const source of owner?.dataSources || []) {
        index.set(String(source.id), { source, order: index.size, owner })
      }
    }
    return index
  })

  function restriction(
    provider,
    id,
    name,
    { reason, tag, explanation, targetId = '' }
  ) {
    return {
      key: `${provider}:${id}`,
      groupKey: `${provider}:${reason}:${targetId}`,
      providerName: $registry.get('builderDataProvider', provider).name,
      name,
      tag,
      explanation,
    }
  }

  function sourceRestriction(id, showOrder) {
    const { dataSource, page } = applicationContext.value
    if (!dataSource?.id) return
    const candidate = sources.value.get(id)
    const current = sources.value.get(String(dataSource.id))
    if (!candidate || !current) return

    if (candidate === current) {
      return restriction(sourceType, id, sourceName.value, {
        reason: 'sourceSelf',
        tag: $i18n.t('dataRestrictions.sourceSelfTag'),
        explanation: $i18n.t('dataRestrictions.sourceSelf'),
      })
    }
    if (page.shared && candidate.owner.id !== page.id) {
      return restriction(sourceType, id, candidate.source.name, {
        reason: 'sourceShared',
        tag: $i18n.t('dataRestrictions.sourceSharedTag'),
        explanation: $i18n.t('dataRestrictions.sourceShared'),
      })
    }
    if (candidate.order > current.order) {
      const item = restriction(sourceType, id, candidate.source.name, {
        reason: 'sourceOrder',
        targetId: dataSource.id,
        tag: $i18n.t('dataRestrictions.sourceOrderTag'),
        explanation: $i18n.t('dataRestrictions.sourceOrder', {
          target: sourceName.value,
        }),
      })
      if (showOrder) {
        item.action = {
          label: $i18n.t('dataRestrictions.reorderSources'),
          run: () => showOrder(candidate.source.id),
        }
      }
      return item
    }
  }

  const inputName = (input) =>
    $registry.get('builderDataProvider', formType).getInputName(input)

  function inputRestriction(input) {
    if (!input || !$registry.get('element', input.type).isFormElement) return
    if (inDataSource.value) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputSource',
        tag: $i18n.t('dataRestrictions.inputSourceTag'),
        explanation: $i18n.t('dataRestrictions.inputSource'),
      })
    }
    if (inOptionSuffix.value) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputOptionSuffix',
        tag: $i18n.t('dataRestrictions.inputOptionSuffixTag'),
        explanation: $i18n.t('dataRestrictions.inputOptionSuffix'),
      })
    }
    const { page, element, dataScope } = applicationContext.value
    if (page.shared) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputShared',
        tag: $i18n.t('dataRestrictions.inputSharedTag'),
        explanation: $i18n.t('dataRestrictions.inputShared'),
      })
    }
    if (!element) return
    if (input.page_id && input.page_id !== page.id) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'sharedInput',
        tag: $i18n.t('dataRestrictions.inputSharedTag'),
        explanation: $i18n.t('dataRestrictions.sharedInput'),
      })
    }

    const repeatId = $registry
      .get('builderDataProvider', formType)
      .getInaccessibleRepeat(element, input)
    if (repeatId) {
      const repeat = $store.getters['element/getElementById'](page, repeatId)
      if (!repeat) return
      const name = $registry.get('element', repeat.type).name
      const suffix =
        repeat.schema_property ||
        sources.value.get(String(repeat.data_source_id))?.source.name
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputRepeat',
        targetId: repeatId,
        tag: $i18n.t('dataRestrictions.inputRepeatTag'),
        explanation: $i18n.t('dataRestrictions.inputRepeat', {
          target: suffix ? `${name} - ${suffix}` : name,
        }),
      })
    }
    if (
      applicationContext.value.expressionLocation === 'visibility' &&
      visibilityTargets.value.has(input.id)
    ) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputVisibility',
        tag: $i18n.t('dataRestrictions.inputVisibilityTag'),
        explanation: $i18n.t('dataRestrictions.inputVisibility'),
      })
    }
    if (
      dataScope &&
      !dataScope.includeTargetDescendants &&
      element.id === input.id
    ) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputSelf',
        tag: $i18n.t('dataRestrictions.inputSelfTag'),
        explanation: $i18n.t('dataRestrictions.inputSelf'),
      })
    }
    if (
      dataScope?.onlyPrecedingFormData &&
      positions.value.get(input.id) > positions.value.get(element.id)
    ) {
      return restriction(formType, input.id, inputName(input), {
        reason: 'inputOrder',
        targetId: element.id,
        tag: $i18n.t('dataRestrictions.inputOrderTag'),
        explanation: $i18n.t('dataRestrictions.inputOrder', {
          target: inputName(element),
        }),
      })
    }
  }

  const pageParameters = computed(() => {
    const page = activePage.value
    return new Set(
      [...(page?.path_params || []), ...(page?.query_params || [])].map(
        ({ name }) => name
      )
    )
  })

  function parameterRestriction(name) {
    if (
      applicationContext.value.page.shared &&
      pageParameters.value.has(name)
    ) {
      return restriction(parameterType, name, name, {
        reason: 'parameterShared',
        tag: $i18n.t('dataRestrictions.parameterSharedTag'),
        explanation: $i18n.t('dataRestrictions.parameterShared'),
      })
    }
  }

  const recordBinding = computed(() => {
    const { builder, element, page, dataScope } = applicationContext.value
    if (inDataSource.value || !element?.type) return {}
    const provider = $registry.get('builderDataProvider', recordType)
    const [source, path, collection] = provider.getDataSourceAndSchemaPath(
      builder,
      page,
      element,
      dataScope
    )
    return { collection, schema: provider.getRecordSchema(source, path) }
  })

  function recordRestriction() {
    const { schema, collection } = recordBinding.value
    if (schema) return
    const name = $i18n.t('currentRecordDataProviderType.chipSourceName')
    return {
      ...restriction(
        recordType,
        recordType,
        name,
        collection
          ? {
              reason: 'recordUnbound',
              tag: $i18n.t('dataRestrictions.recordUnboundTag'),
              explanation: $i18n.t('dataRestrictions.recordUnbound'),
            }
          : {
              reason: 'recordOutside',
              tag: $i18n.t('dataRestrictions.recordOutsideTag'),
              explanation: $i18n.t('dataRestrictions.recordOutside'),
            }
      ),
      nameIndex: 0,
    }
  }

  const actions = computed(() => {
    const { page, element, workflowAction } = applicationContext.value
    if (
      inDataSource.value ||
      !workflowAction?.id ||
      !element ||
      !props.dataProvidersAllowed.includes(actionType)
    ) {
      return new Map()
    }
    const sorted = $store.getters[
      'builderWorkflowAction/getElementWorkflowActions'
    ](page, element.id)
    return new Map(
      sorted.map((action, index) => [String(action.id), { action, index }])
    )
  })

  const currentAction = computed(() =>
    actions.value.get(String(applicationContext.value.workflowAction?.id))
  )
  const actionName = computed(
    () => $registry.get('workflowAction', currentAction.value.action.type).label
  )

  // Table fields and menu items can each define a separate click event.
  const eventNames = computed(() => {
    const { element } = applicationContext.value
    const events = $registry.get('element', element.type).getEvents(element)
    return new Map(events.map(({ name, label }) => [name, label]))
  })

  function actionRestriction(id) {
    const candidate = actions.value.get(id)
    const current = currentAction.value
    if (!candidate || !current) return
    const type = $registry.get('workflowAction', candidate.action.type)
    const { event } = candidate.action
    if (event !== current.action.event) {
      return restriction(actionType, id, type.label, {
        reason: 'actionEvent',
        targetId: event,
        tag: $i18n.t('dataRestrictions.actionEventTag'),
        explanation: $i18n.t('dataRestrictions.actionEvent', {
          event: eventNames.value.get(event) || event,
        }),
      })
    }
    if (type.returnsData === false) {
      return restriction(actionType, id, type.label, {
        reason: 'actionNoOutput',
        tag: $i18n.t('dataRestrictions.actionNoOutputTag'),
        explanation: $i18n.t('dataRestrictions.actionNoOutput'),
      })
    }
    if (candidate === current) {
      return restriction(actionType, id, type.label, {
        reason: 'actionSelf',
        tag: $i18n.t('dataRestrictions.actionSelfTag'),
        explanation: $i18n.t('dataRestrictions.actionSelf'),
      })
    }
    if (candidate.index > current.index) {
      // A workflow's draft cannot tell us whether its published trigger waits
      // for a response. Reordering alone might not make a result available.
      const startsWorkflow = candidate.action.type === 'start_workflow'
      const target = actionName.value
      return restriction(actionType, id, type.label, {
        reason: startsWorkflow ? 'workflowOrder' : 'actionOrder',
        targetId: current.action.id,
        tag: $i18n.t('dataRestrictions.actionOrderTag'),
        explanation: startsWorkflow
          ? $i18n.t('dataRestrictions.workflowOrder', { target })
          : $i18n.t('dataRestrictions.actionOrder', { target }),
      })
    }
  }

  function isProviderAllowed(type) {
    if (type === formType && (inDataSource.value || inOptionSuffix.value))
      return false
    return !(
      applicationContext.value.page?.shared &&
      [formType, parameterType].includes(type)
    )
  }

  function elementLocation() {
    const { element, page } = applicationContext.value
    if (!element?.type) return
    if (page.shared) {
      const root = $store.getters['element/getAncestors'](page, element, {
        includeSelf: true,
      })[0]
      if (root.type === 'header') return $i18n.t('dataRestrictions.header')
      if (root.type === 'footer') return $i18n.t('dataRestrictions.footer')
    }
    return $i18n.t('dataRestrictions.element', { name: inputName(element) })
  }

  function getRestrictions() {
    const items = []
    let location
    if (inDataSource.value) {
      const name = sourceName.value
      location = filterForm
        ? $i18n.t('dataRestrictions.sourceFilter', { name })
        : $i18n.t('dataRestrictions.source', { name })
      for (const id of sources.value.keys()) {
        const item = sourceRestriction(id, showDataSourceOrder)
        if (item) items.push(item)
      }
    } else if (currentAction.value) {
      location = $i18n.t('dataRestrictions.action', { name: actionName.value })
      for (const id of actions.value.keys()) {
        const item = actionRestriction(id)
        if (item) items.push(item)
      }
    } else {
      location = elementLocation()
    }
    if (!isProviderAllowed(formType) || applicationContext.value.element) {
      for (const page of pages.value) {
        for (const element of $store.getters['element/getElementsOrdered'](
          page
        ) || []) {
          const item = inputRestriction(element)
          if (item) items.push(item)
        }
      }
    }
    if (!isProviderAllowed(parameterType)) {
      for (const name of pageParameters.value) {
        items.push(parameterRestriction(name))
      }
    }
    if (props.dataProvidersAllowed.includes(recordType) || inDataSource.value) {
      const item = recordRestriction()
      if (
        item &&
        pages.value.some((page) =>
          $store.getters['element/getElementsOrdered'](page)?.some(
            ({ type }) => type === 'repeat' || type === 'table'
          )
        )
      )
        items.push(item)
    }
    return { items, location }
  }

  function getPathRestriction(path) {
    if (path.length < 2 || path.some((part) => !part)) return
    const [provider, id] = path
    if (provider === sourceType) return sourceRestriction(id)
    if (provider === actionType) return actionRestriction(id)
    if (provider === recordType) return recordRestriction()
    if (provider === parameterType && path.length === 2)
      return parameterRestriction(id)
    if (provider === formType) {
      const input = $store.getters['element/getElementByIdInPages'](
        pages.value.filter((page) => page.elementMap),
        id
      )
      return inputRestriction(input)
    }
  }

  return {
    applicationContext,
    getRestrictions,
    getPathRestriction,
    isProviderAllowed,
  }
}
