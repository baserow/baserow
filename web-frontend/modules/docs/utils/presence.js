import { computed, onBeforeUnmount, watch } from 'vue'
import { useNuxtApp } from '#imports'

import { getPresenceColor } from '@baserow/modules/core/utils/presenceColors'
import { getPresenceVisibleUsers } from '@baserow/modules/database/utils/presence'
import {
  DocsPresence,
  docsPresencePluginKey,
  getPresenceSelection,
} from '@baserow/modules/docs/editor/presence'

// Mirrors `DocsPageType.get_presence_space_name` in the backend.
export function docsPresenceSpaceName(docsId) {
  return `docs-${docsId}`
}

// The selection is sent at most this often while typing or moving around.
const FOCUS_THROTTLE_MS = 150

/**
 * Presence on a docs page: everyone who has the docs open shares one presence
 * space, and tells the others which page they're on and their selection in it.
 *
 * @param {object} options
 * @param {object} options.page The open page.
 * @param {import('vue').Ref} options.editor The page's editor, once loaded.
 * @returns {{ others: import('vue').ComputedRef, extension: object }} The
 *   others on this page, one per connection, and the editor extension showing
 *   their carets.
 */
export function useDocsPresence({ page, editor }) {
  const nuxtApp = useNuxtApp()
  const { $store, $realtime, $i18n } = nuxtApp
  const enabled = getPresenceVisibleUsers(nuxtApp) > 0
  const spaceName = docsPresenceSpaceName(page.docs_id)
  const userId = $store.getters['auth/getUserId']

  const members = computed(
    () => $store.state.presence.spaces[spaceName]?.members ?? {}
  )
  // Nothing is sent while alone, and everything again once someone arrives.
  const hasOthers = computed(() => Object.keys(members.value).length > 0)
  const others = computed(() =>
    Object.entries(members.value)
      .filter(
        ([, { user_id: id, focus }]) =>
          id !== userId &&
          focus?.type === 'docs_page' &&
          focus.page_id === page.id
      )
      .map(([presenceId, { user_id: id, focus }]) => ({
        presenceId,
        userId: id,
        name:
          $store.getters['workspace/getUserById'](id)?.name ??
          $i18n.t('docsPresence.unknownUser'),
        color: getPresenceColor(id, presenceId),
        anchor: focus.anchor,
        head: focus.head,
      }))
  )

  let timer = null
  let lastSent = 0
  function send() {
    timer = null
    if (!hasOthers.value) return
    lastSent = Date.now()
    $realtime.sendFocus(
      'docs',
      { docs_id: page.docs_id },
      {
        type: 'docs_page',
        page_id: page.id,
        ...(getPresenceSelection(editor.value?.view) ?? {
          anchor: null,
          head: null,
        }),
      }
    )
  }
  // Sends after the editor has updated the Yjs document, so the positions
  // point at text that exists, and at most once per throttle window.
  function scheduleSend() {
    if (!enabled || timer) return
    timer = setTimeout(
      send,
      Math.max(0, lastSent + FOCUS_THROTTLE_MS - Date.now())
    )
  }
  watch(hasOthers, (value) => value && scheduleSend(), { immediate: true })

  watch(others, () => {
    const view = editor.value?.view
    if (view && !view.isDestroyed) {
      view.dispatch(view.state.tr.setMeta(docsPresencePluginKey, true))
    }
  })

  onBeforeUnmount(() => clearTimeout(timer))

  return {
    others,
    extension: DocsPresence.configure({
      getRemotes: () => others.value,
      onSelectionChange: scheduleSend,
    }),
  }
}
