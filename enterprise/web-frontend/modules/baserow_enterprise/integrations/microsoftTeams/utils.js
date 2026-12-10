import axios from 'axios'
import { reactive } from 'vue'

import { toFormulaStringLiteral } from '@baserow/modules/core/formula'

export const DESTINATION_TYPE = { CHANNEL: 'channel', CHAT: 'chat' }

// The ids each destination type sends to.
export const DESTINATION_ID_FIELDS = {
  [DESTINATION_TYPE.CHANNEL]: ['team_id', 'channel_id'],
  [DESTINATION_TYPE.CHAT]: ['chat_id'],
}

const STRING_LITERAL = /^\s*'((?:[^'\\]|\\.)*)'\s*$/

/**
 * The id a formula holds, when it's only a string literal, like the ones the
 * pickers write.
 *
 * @param {Object} formula A formula object.
 * @returns {string|null} The id, or null when the formula is empty or more
 *   than a literal.
 */
export function literalFromFormula(formula) {
  if (formula?.mode && formula.mode !== 'simple') {
    return null
  }
  const match = STRING_LITERAL.exec(formula?.formula || '')
  return match ? match[1].replace(/\\(.)/g, '$1') : null
}

/**
 * @param {string} id The picked id.
 * @returns {Object} The formula object of it as a string literal.
 */
export function formulaForLiteral(id) {
  return { formula: id ? toFormulaStringLiteral(id) : '', mode: 'simple' }
}

/**
 * @param {Object} formula A formula object.
 * @returns {boolean} Whether it's empty.
 */
export function isFormulaEmpty(formula) {
  return !formula?.formula?.trim()
}

/**
 * A list the backend gives for some params, loaded again whenever they
 * change. A change cancels the request in flight, so an answer for earlier
 * params, e.g. another account or team, can never replace the list.
 *
 * Call it from `created`: the params usually read the component's computed
 * properties, which `setup` runs before.
 *
 * @param {Object} vm The component, whose unmount stops the list and cancels
 *   its request.
 * @param {Function} params Returns the params to load the list for, or null
 *   when no list is wanted. Compared by value, so returning equal params
 *   again doesn't reload.
 * @param {Function} fetch `(params, signal)` returning the request.
 * @param {Function} errorMessage The message when the error has none to show.
 * @returns {Object} Reactive `items`, `loading` and `error`.
 */
export function watchRemoteList(vm, params, fetch, errorMessage) {
  const list = reactive({ items: [], loading: false, error: '' })
  vm.$watch(
    () => JSON.stringify(params() ?? null),
    async (key, oldKey, onCleanup) => {
      const current = JSON.parse(key)
      list.items = []
      list.error = ''
      list.loading = current !== null
      if (current === null) {
        return
      }
      const controller = new AbortController()
      onCleanup(() => controller.abort())
      try {
        const { data } = await fetch(current, controller.signal)
        list.items = data
      } catch (error) {
        if (axios.isCancel(error)) {
          return
        }
        if (!error.handler) throw error
        error.handler.handled()
        list.error = error.handler.detail || errorMessage()
      } finally {
        // A cancelled request's successor owns the state now.
        if (!controller.signal.aborted) {
          list.loading = false
        }
      }
    },
    { immediate: true }
  )
  return list
}
