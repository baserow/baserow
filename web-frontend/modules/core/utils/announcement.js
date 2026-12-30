import { shallowRef } from 'vue'

// Each Nuxt app owns its live regions, including the timer and pending text.
// Keep DOM references out of the serialized store.
export function createAnnouncer() {
  const regions = []
  const activeDialog = shallowRef(null)
  const pending = new Set()
  let timer

  function clearPending() {
    clearTimeout(timer)
    timer = null
    pending.clear()
  }

  function register(messages, dialog, scope) {
    const previous = regions.at(-1)
    if (previous) {
      // A newly opened dialog must not read the previous screen's results.
      clearPending()
      previous.messages.status = ''
      previous.messages.alert = ''
    }
    const region = { messages, dialog, scope }
    regions.push(region)
    activeDialog.value = dialog
    return () => {
      regions.splice(regions.indexOf(region), 1)
      activeDialog.value = regions.at(-1)?.dialog ?? null
      // When an action closes its own dialog, deliver its result to the parent.
      if (!regions.length) {
        clearPending()
      }
    }
  }

  function flush() {
    const { messages } = regions.at(-1)
    const batch = new Map()
    for (const { message, urgent } of pending) {
      if (urgent || !batch.has(message)) {
        batch.set(message, urgent ? 'alert' : 'status')
      }
    }
    for (const [message, role] of batch) {
      messages[role] = [messages[role], message].filter(Boolean).join(' ')
    }
    clearPending()
  }

  /**
   * Announce localized text after an action completes. Only blocking failures
   * should interrupt speech. Call the returned function to retract a stale
   * result before the next live region update.
   */
  function announce(message, { urgent = false, source, scope } = {}) {
    const region = regions.at(-1)
    if (!region || !message) {
      return
    }
    // Async work in a covered view can finish after a dialog takes over.
    // Menus teleported to body still belong to their Vue parent dialog.
    if (
      scope
        ? scope !== region.scope
        : source && region.dialog && !region.dialog.contains(source)
    ) {
      return
    }
    // A separate empty render lets consecutive identical results be heard.
    region.messages[urgent ? 'alert' : 'status'] = ''
    const entry = { message, urgent }
    pending.add(entry)
    timer ??= setTimeout(flush, 50)
    return () => pending.delete(entry)
  }

  // A save can finish after its dialog closes. Only the original region
  // or one of its parents may receive the result, never a newly opened dialog.
  function captureAnnouncer() {
    const targets = regions.slice()
    return (message) => {
      if (targets.includes(regions.at(-1))) {
        return announce(message)
      }
    }
  }

  return { register, announce, activeDialog, captureAnnouncer }
}
