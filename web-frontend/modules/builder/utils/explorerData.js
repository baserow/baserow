import { computed, isReactive } from 'vue'

// Index only metadata. Values stay in the store and are read by visible rows.
// A page owns its source order, even while the selected element changes.
const sourceIndexes = new WeakMap()

export function getPageSourceIndex(page) {
  const sources = page?.dataSources
  if (!sources) return new Map()
  const build = () =>
    new Map(
      sources.map((source, order) => [
        String(source.id),
        { source, order, owner: page },
      ])
    )

  // Plain snapshots can change without notifying Vue.
  if (!isReactive(sources)) return build()
  if (!sourceIndexes.has(sources)) sourceIndexes.set(sources, computed(build))
  return sourceIndexes.get(sources).value
}

export function getExplorerSource($store, { page, builder }, sourceId) {
  const local = getPageSourceIndex(page).get(sourceId)
  if (local) return local
  const shared = $store.getters['page/getSharedPage'](builder)
  return getPageSourceIndex(shared).get(sourceId)
}

// The schema, preview and diagnostics need the same order. Only actions
// preceding the current action within its event can contribute results.
const actionIndexes = new WeakMap()

export function getExplorerActions($store, context) {
  const build = () => {
    const { page, element, workflowAction } = context
    const all = new Map()
    const previous = new Map()
    if (workflowAction && element) {
      const actions = $store.getters[
        'builderWorkflowAction/getElementWorkflowActions'
      ](page, element.id)
      for (const action of actions) {
        const id = String(action.id)
        all.set(id, { action, index: all.size })
        if (
          action.event === workflowAction.event &&
          !all.has(String(workflowAction.id))
        ) {
          previous.set(id, action)
        }
      }
    }
    return { all, previous }
  }
  if (!isReactive(context.page?.workflowActions)) return build()
  if (!actionIndexes.has(context)) actionIndexes.set(context, computed(build))
  return actionIndexes.get(context).value
}
