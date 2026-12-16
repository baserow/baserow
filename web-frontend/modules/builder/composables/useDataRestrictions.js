import { computed, inject, unref } from 'vue'
import { DataSourceDataProviderType } from '@baserow/modules/builder/dataProviderTypes'

/**
 * The editor needs the same explanation in two places. Chips and validation
 * look up just their path. Only an open explorer asks for the complete list.
 * Neither call needs a schema, a sample or a request.
 */
export function useDataRestrictions(applicationContext) {
  const { $store, $registry, $i18n } = useNuxtApp()
  const currentPage = inject('currentPage', null)
  const filterForm = inject('serviceFilterForm', null)
  const editingName = inject('editingDataSourceName', null)
  const sourceType = DataSourceDataProviderType.getType()

  const sourceName = computed(
    () => unref(editingName) || applicationContext.value.dataSource?.name
  )

  // Order in the store reflects moves immediately, before the server replies.
  // Shared sources run first. A shared owner's page is not the active page.
  const sources = computed(() => {
    const { builder, page } = applicationContext.value
    const shared = $store.getters['page/getSharedPage'](builder)
    const active = unref(currentPage) || page
    const index = new Map()
    for (const owner of new Set([shared, active])) {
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

  function sourceRestriction(id) {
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
      return restriction(sourceType, id, candidate.source.name, {
        reason: 'sourceOrder',
        targetId: dataSource.id,
        tag: $i18n.t('dataRestrictions.sourceOrderTag'),
        explanation: $i18n.t('dataRestrictions.sourceOrder', {
          target: sourceName.value,
        }),
      })
    }
  }

  function getRestrictions() {
    const items = []
    let location
    if (applicationContext.value.dataSource?.id) {
      const name = sourceName.value
      location = filterForm
        ? $i18n.t('dataRestrictions.sourceFilter', { name })
        : $i18n.t('dataRestrictions.source', { name })
      for (const id of sources.value.keys()) {
        const item = sourceRestriction(id)
        if (item) items.push(item)
      }
    }
    return { items, location }
  }

  function getPathRestriction(path) {
    if (path.length < 2 || path.some((part) => !part)) return
    const [provider, id] = path
    if (provider === sourceType) return sourceRestriction(id)
  }

  return { getRestrictions, getPathRestriction }
}
