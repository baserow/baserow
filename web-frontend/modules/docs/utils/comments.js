import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useNuxtApp } from '#imports'

import { notifyIf } from '@baserow/modules/core/utils/error'
import DocsService from '@baserow/modules/docs/services/docs'
import {
  DocsComments,
  getSelectionAnchor,
  refreshComments,
  resolveAnchor,
} from '@baserow/modules/docs/editor/comments'

// The id of the thread someone is writing the first comment of.
export const DRAFT_THREAD_ID = 'draft'

// The comments of the pages open in this browser, by page id, so realtime
// events can reach them.
const openPages = new Map()

export const registerCommentRealtimeEvents = (realtime) => {
  realtime.registerEvent('docs_comment_thread_updated', (context, data) => {
    openPages.get(data.page_id)?.upsert(data.thread)
  })
}

/**
 * Whether a comment has nothing in it, like an empty paragraph.
 */
export function isEmptyMessage(message) {
  const hasContent = (node) =>
    (node.type === 'text' && node.text.trim() !== '') ||
    node.type === 'mention' ||
    (node.content ?? []).some(hasContent)
  return !message || typeof message !== 'object' || !hasContent(message)
}

const hasComments = (thread) => thread.comments.length > 0

/**
 * The comment threads of a page: loads them, keeps them up to date with what
 * others do, and highlights the text they're on in the editor.
 *
 * @param {object} options
 * @param {object} options.page The open page.
 * @param {import('vue').Ref} options.editor The page's editor, once loaded.
 * @param {Function} options.onComment Called by the comment shortcut.
 */
export function useDocsComments({ page, editor, onComment = () => false }) {
  const { $client, $store: store } = useNuxtApp()
  const service = DocsService($client)
  // Every thread this browser knows, also those without comments left.
  const allThreads = ref([])
  const threads = computed(() => allThreads.value.filter(hasComments))
  const loaded = ref(false)
  const loadFailed = ref(false)
  // The thread shown open in the panel and highlighted in the page.
  const activeId = ref(null)
  // The text a new thread is about, while its first comment is written.
  const draft = ref(null)
  // Replies being written, by thread id. A reply box goes away when its thread
  // closes, also when someone else resolves it, so the text is kept here.
  const unsentReplies = new Map()

  // Changes arrive both as responses and as realtime events, in any order, so
  // an older copy of a thread doesn't replace a newer one. A thread whose
  // comments were all deleted is kept, or an older copy would bring it back.
  function upsert(thread) {
    const index = allThreads.value.findIndex((t) => t.id === thread.id)
    if (index === -1) {
      allThreads.value = [...allThreads.value, thread]
    } else if (
      new Date(thread.updated_on) >=
      new Date(allThreads.value[index].updated_on)
    ) {
      allThreads.value = allThreads.value.map((t, i) =>
        i === index ? thread : t
      )
    }
    if (
      activeId.value === thread.id &&
      !threads.value.some((t) => t.id === thread.id)
    ) {
      activeId.value = null
    }
  }

  // Only in the browser: a server render never unmounts, so it would stay.
  onMounted(() => openPages.set(page.id, { upsert }))
  onBeforeUnmount(() => openPages.delete(page.id))

  // Resolved threads leave the page, like in Notion.
  const highlighted = computed(() => [
    ...threads.value.filter((t) => !t.resolved && t.anchor),
    ...(draft.value
      ? [{ id: DRAFT_THREAD_ID, anchor: draft.value.anchor }]
      : []),
  ])
  watch([highlighted, activeId, editor], () => refreshComments(editor.value))

  async function load() {
    try {
      const before = allThreads.value
      const { data } = await service.getCommentThreads(page.id)
      // What changed while loading may be newer than the loaded copy.
      const changed = allThreads.value.filter((t) => !before.includes(t))
      allThreads.value = data
      changed.forEach(upsert)
      loaded.value = true
    } catch (error) {
      loadFailed.value = true
      notifyIf(error, 'docs')
    }
  }

  /**
   * Starts a thread on the selected text, which stays highlighted while the
   * first comment is written.
   *
   * @return Whether text was selected.
   */
  function startThread() {
    const selection = editor.value && getSelectionAnchor(editor.value.state)
    if (!selection) return false
    draft.value = selection
    activeId.value = DRAFT_THREAD_ID
    return true
  }

  function cancelDraft() {
    draft.value = null
    if (activeId.value === DRAFT_THREAD_ID) activeId.value = null
  }

  /**
   * @return Whether the page takes the focus, which it can't when read-only.
   */
  function focusPage() {
    if (!editor.value?.isEditable) return false
    return editor.value.commands.focus(null, { scrollIntoView: false })
  }

  // Each change returns the whole thread, which replaces the one shown.
  async function run(request) {
    try {
      const { data } = await request
      upsert(data)
      return data
    } catch (error) {
      notifyIf(error, 'docs')
      return null
    }
  }

  async function createThread(message, { onPage = false } = {}) {
    const { anchor, quote } = onPage ? {} : (draft.value ?? {})
    const thread = await run(
      service.createCommentThread(page.id, { anchor, quote, message })
    )
    if (thread) {
      if (!onPage) draft.value = null
      activeId.value = thread.id
    }
    return thread
  }

  async function reply(thread, message) {
    const updated = await run(service.replyToCommentThread(thread.id, message))
    if (updated) unsentReplies.delete(thread.id)
    return updated
  }

  const editComment = (comment, message) =>
    run(service.updateComment(comment.id, message))

  async function setResolved(thread, resolved) {
    const updated = await run(service.resolveCommentThread(thread.id, resolved))
    if (updated && resolved && activeId.value === thread.id) {
      activeId.value = null
    }
  }

  // The comment goes to the trash, so it can be restored from the toast, the
  // trash or with undo.
  async function deleteComment(comment) {
    if (await run(service.deleteComment(comment.id))) {
      store.dispatch('toast/restore', {
        trash_item_type: 'docs_comment',
        trash_item_id: comment.id,
      })
    }
  }

  /**
   * Opens a thread and scrolls its text into view in the page.
   */
  function open(threadId) {
    activeId.value = threadId
    const thread = threads.value.find((t) => t.id === threadId)
    const e = editor.value
    const range = thread && e && resolveAnchor(e.state, thread.anchor)
    if (range) {
      e.view.domAtPos(range.from).node?.parentElement?.scrollIntoView?.({
        block: 'center',
        behavior: 'smooth',
      })
    }
  }

  /**
   * @return Whether the text a thread is on is still in the page.
   */
  function isOnPage(thread) {
    const e = editor.value
    return !thread.anchor || !e || !!resolveAnchor(e.state, thread.anchor)
  }

  /**
   * @return The threads in the order they come in the page: comments on the
   *   whole page first, then by where their text is, and threads whose text
   *   was deleted last.
   */
  function sortByPosition(list) {
    const e = editor.value
    const position = (thread) => {
      if (!thread.anchor) return -1
      const range = e && resolveAnchor(e.state, thread.anchor)
      return range ? range.from : Number.MAX_SAFE_INTEGER
    }
    return [...list].sort(
      (a, b) =>
        position(a) - position(b) || a.created_on.localeCompare(b.created_on)
    )
  }

  const extension = DocsComments.configure({
    getThreads: () => highlighted.value,
    getActiveId: () => activeId.value,
    onOpen: (threadId) => {
      if (threadId !== DRAFT_THREAD_ID) open(threadId)
    },
    onComment: () => onComment(),
  })

  return {
    threads,
    loaded,
    loadFailed,
    activeId,
    draft,
    unsentReplies,
    extension,
    load,
    startThread,
    cancelDraft,
    focusPage,
    createThread,
    reply,
    editComment,
    setResolved,
    deleteComment,
    open,
    isOnPage,
    sortByPosition,
    upsert,
  }
}
