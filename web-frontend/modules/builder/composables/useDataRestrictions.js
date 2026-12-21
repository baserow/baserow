import { computed, inject, unref } from 'vue'
import {
  getExplorerActions,
  getPageSourceIndex,
} from '@baserow/modules/builder/utils/explorerData'
import { getFormInputRestriction } from '@baserow/modules/builder/utils/formInputScope'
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

  // Shared sources run first. Within a page use the same live order as
  // the schema and sample lookup, including while a move is pending.
  const sourceIndexes = computed(() => pages.value.map(getPageSourceIndex))

  function findSource(id) {
    for (const index of sourceIndexes.value) {
      const match = index.get(id)
      if (match) return match
    }
  }

  function restriction(provider, id, name, { tag, explanation }) {
    return {
      identifier: String(id),
      providerName: $registry.get('builderDataProvider', provider).name,
      name,
      tag,
      explanation,
    }
  }

  function sourceRestriction(id, showOrder) {
    const { dataSource, page } = applicationContext.value
    if (!dataSource?.id) return
    const candidate = findSource(id)
    const current = findSource(String(dataSource.id))
    if (!candidate || !current) return

    if (candidate === current) {
      return restriction(sourceType, id, sourceName.value, {
        tag: $i18n.t('dataRestrictions.sourceSelfTag'),
        explanation: $i18n.t('dataRestrictions.sourceSelf'),
      })
    }
    if (page.shared && candidate.owner.id !== page.id) {
      return restriction(sourceType, id, candidate.source.name, {
        tag: $i18n.t('dataRestrictions.sourceSharedTag'),
        explanation: $i18n.t('dataRestrictions.sourceShared'),
      })
    }
    if (
      candidate.owner.id === current.owner.id &&
      candidate.order > current.order
    ) {
      const item = restriction(sourceType, id, candidate.source.name, {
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
        tag: $i18n.t('dataRestrictions.inputSourceTag'),
        explanation: $i18n.t('dataRestrictions.inputSource'),
      })
    }
    if (inOptionSuffix.value) {
      return restriction(formType, input.id, inputName(input), {
        tag: $i18n.t('dataRestrictions.inputOptionSuffixTag'),
        explanation: $i18n.t('dataRestrictions.inputOptionSuffix'),
      })
    }
    const decision = getFormInputRestriction(
      $store,
      applicationContext.value,
      input
    )
    if (!decision) return
    const { reason, targetId } = decision
    const { page, element } = applicationContext.value
    const params = {}
    if (reason === 'inputRepeat') {
      const repeat = $store.getters['element/getElementById'](page, targetId)
      if (!repeat) return
      const name = $registry.get('element', repeat.type).name
      const suffix =
        repeat.schema_property ||
        findSource(String(repeat.data_source_id))?.source.name
      params.target = suffix ? `${name} - ${suffix}` : name
    } else if (reason === 'inputOrder') {
      params.target = inputName(element)
    }
    const tag = reason === 'sharedInput' ? 'inputShared' : reason
    return restriction(formType, input.id, inputName(input), {
      tag: $i18n.t(`dataRestrictions.${tag}Tag`),
      explanation: $i18n.t(`dataRestrictions.${reason}`, params),
    })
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
              tag: $i18n.t('dataRestrictions.recordUnboundTag'),
              explanation: $i18n.t('dataRestrictions.recordUnbound'),
            }
          : {
              tag: $i18n.t('dataRestrictions.recordOutsideTag'),
              explanation: $i18n.t('dataRestrictions.recordOutside'),
            }
      ),
      nameIndex: 0,
    }
  }

  const actions = computed(() => {
    const { element, workflowAction } = applicationContext.value
    if (
      inDataSource.value ||
      !workflowAction?.id ||
      !element ||
      !props.dataProvidersAllowed.includes(actionType)
    ) {
      return new Map()
    }
    return getExplorerActions($store, applicationContext.value).all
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
        tag: $i18n.t('dataRestrictions.actionEventTag'),
        explanation: $i18n.t('dataRestrictions.actionEvent', {
          event: eventNames.value.get(event) || event,
        }),
      })
    }
    if (type.returnsData === false) {
      return restriction(actionType, id, type.label, {
        tag: $i18n.t('dataRestrictions.actionNoOutputTag'),
        explanation: $i18n.t('dataRestrictions.actionNoOutput'),
      })
    }
    if (candidate === current) {
      return restriction(actionType, id, type.label, {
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

  // Build display-only leaves when the picker opens. Keep them out of the
  // hierarchy used to resolve chips, validate paths and read sample values.
  function getExplorerDataNodes(nodes) {
    const groups = new Map(nodes.map((group) => [group.identifier, group]))

    // Walk the original order once, since locked inputs and actions can
    // sit between usable siblings. Reuse the existing nodes and their schemas.
    function mergeGroup(type, entries, getRestriction) {
      const group = groups.get(type)
      const available = new Map(
        group?.nodes.map((node) => [node.identifier, node])
      )
      const children = []
      for (const entry of entries) {
        const id = String(entry.id ?? entry)
        const existing = available.get(id) || available.get(`hint_${id}`)
        if (existing) {
          children.push(existing)
          continue
        }
        const item = getRestriction(entry)
        if (item) {
          children.push({
            identifier: item.identifier,
            name: item.name,
            restriction: item,
          })
        }
      }
      if (children.length) {
        groups.set(type, {
          ...group,
          identifier: type,
          name: group?.name ?? $registry.get('builderDataProvider', type).name,
          nodes: children,
        })
      }
    }

    if (inDataSource.value) {
      mergeGroup(
        sourceType,
        sourceIndexes.value.flatMap((index) => [...index.keys()]),
        (id) => sourceRestriction(id, showDataSourceOrder)
      )
    } else if (currentAction.value) {
      mergeGroup(actionType, actions.value.keys(), actionRestriction)
    }
    if (!isProviderAllowed(formType) || applicationContext.value.element) {
      const elements = pages.value.flatMap(
        (page) => $store.getters['element/getElementsOrdered'](page) || []
      )
      mergeGroup(formType, elements, inputRestriction)
    }
    if (!isProviderAllowed(parameterType)) {
      mergeGroup(parameterType, pageParameters.value, parameterRestriction)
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
        mergeGroup(recordType, [recordType], () => item)
    }
    return [...groups.values()]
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
    getExplorerDataNodes,
    getPathRestriction,
    isProviderAllowed,
  }
}
