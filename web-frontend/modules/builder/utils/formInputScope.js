import { computed, isReactive } from 'vue'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

// Page order is shared by all formulas. Reordering or replacing the ordered
// elements must invalidate the lookup used by both previews and diagnostics.
const positions = new WeakMap()

function getPositions(elements) {
  const build = () => new Map(elements.map(({ id }, index) => [id, index]))
  if (!isReactive(elements)) return build()
  if (!positions.has(elements)) positions.set(elements, computed(build))
  return positions.get(elements).value
}

/**
 * The editor uses the same decision for a saved path, a selectable node,
 * its sample and its explanation. An undefined result means it is available.
 */
export function getFormInputRestriction($store, context, input) {
  const {
    page,
    element,
    dataScope = DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
    expressionLocation,
  } = context
  if (page.shared) return { reason: 'inputShared' }
  if (!element) return
  if (input.page_id && input.page_id !== page.id)
    return { reason: 'sharedInput' }

  // Compare whole segments. Repeat 1 isn't an ancestor of Repeat 10.
  const namespace = $store.getters['element/getElementNamespacePath']
  const targetPath = namespace(element)
  const repeat = namespace(input).find((id, index) => targetPath[index] !== id)
  if (repeat !== undefined) return { reason: 'inputRepeat', targetId: repeat }

  if (dataScope.includeTargetDescendants) return
  const visibility = expressionLocation === 'visibility'
  if (element.id === input.id) {
    return { reason: visibility ? 'inputVisibility' : 'inputSelf' }
  }

  if (dataScope.onlyPrecedingFormData) {
    // Descendants always follow their parent in page order.
    const order = getPositions(
      $store.getters['element/getElementsOrdered'](page)
    )
    const target = order.get(element.id)
    if (target === undefined || order.get(input.id) >= target) {
      return { reason: 'inputOrder', targetId: element.id }
    }
    return
  }

  const ancestors = $store.getters['element/getAncestors'](page, input)
  if (ancestors.some(({ id }) => id === element.id)) {
    return { reason: visibility ? 'inputVisibility' : 'inputSelf' }
  }
}
