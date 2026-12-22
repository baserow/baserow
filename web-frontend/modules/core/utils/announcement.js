import { shallowRef } from 'vue'

export const activeDialog = shallowRef(null)

// Only mounted components register here. Server renders never share messages.
// A dialog can make the rest of the document inert, including the app region.
const regions = []
const pending = new Map()
let timer

export function registerLiveRegion(messages, dialog) {
  const region = { messages, dialog }
  const previous = regions.at(-1)
  if (previous) {
    previous.messages.status = ''
    previous.messages.alert = ''
  }
  regions.push(region)
  activeDialog.value = dialog
  return () => {
    regions.splice(regions.indexOf(region), 1)
    activeDialog.value = regions.at(-1)?.dialog ?? null
    if (!regions.length) {
      clearTimeout(timer)
      timer = null
      pending.clear()
    }
  }
}

/**
 * Pass localized text once the user's action succeeds. Only blocking failures
 * should interrupt speech. Never put focusable controls in the live region.
 */
export function announce(message, { urgent = false } = {}) {
  const region = regions.at(-1)
  if (!region || !message) {
    return
  }

  // Clear in a separate render so two successive actions with the same result
  // are audible. Coalesce duplicate notifications from a single update.
  const channel = urgent ? 'alert' : 'status'
  region.messages[channel] = ''
  if (urgent || !pending.has(message)) {
    pending.set(message, channel)
  }
  if (timer == null) {
    timer = setTimeout(() => {
      const active = regions.at(-1).messages
      const batch = { status: [], alert: [] }
      for (const [text, role] of pending) {
        batch[role].push(text)
      }
      for (const role of ['status', 'alert']) {
        if (batch[role].length) {
          active[role] = batch[role].join(' ')
        }
      }
      pending.clear()
      timer = null
    }, 50)
  }
}
