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
  realtime.registerEvent('docs_comment_thread_deleted', (context, data) => {
    openPages.get(data.page_id)?.remove(data.thread_id)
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
  const { $client } = useNuxtApp()
  const service = DocsService($client)
  const threads = ref([])
  const loaded = ref(false)
  const loadFailed = ref(false)
  // The thread shown open in the panel and highlighted in the page.
  const activeId = ref(null)
  // The text a new thread is about, while its first comment is written.
  const draft = ref(null)

  // Changes arrive both as responses and as realtime events, in any order,
  // so a thread deleted here doesn't come back and an older copy of a thread
  // doesn't replace a newer one.
  const deletedIds = new Set()
  // A copy sent before a comment was deleted here can still arrive later,
  // and it's newer than the thread this browser has.
  const deletedCommentIds = new Set()

  function upsert(thread) {
    if (deletedIds.has(thread.id)) return
    if (thread.comments.some((c) => deletedCommentIds.has(c.id))) {
      thread = {
        ...thread,
        comments: thread.comments.filter((c) => !deletedCommentIds.has(c.id)),
      }
    }
    const index = threads.value.findIndex((t) => t.id === thread.id)
    if (index === -1) {
      threads.value = [...threads.value, thread]
    } else if (
      new Date(thread.updated_on) >= new Date(threads.value[index].updated_on)
    ) {
      threads.value = threads.value.map((t, i) => (i === index ? thread : t))
    }
  }

  function remove(threadId) {
    deletedIds.add(threadId)
    threads.value = threads.value.filter((t) => t.id !== threadId)
    if (activeId.value === threadId) activeId.value = null
  }

  // Only in the browser: a server render never unmounts, so it would stay.
  onMounted(() => openPages.set(page.id, { upsert, remove }))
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
      const { data } = await service.getCommentThreads(page.id)
      threads.value = data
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

  const reply = (thread, message) =>
    run(service.replyToCommentThread(thread.id, message))

  const editComment = (comment, message) =>
    run(service.updateComment(comment.id, message))

  async function setResolved(thread, resolved) {
    const updated = await run(service.resolveCommentThread(thread.id, resolved))
    if (updated && resolved && activeId.value === thread.id) {
      activeId.value = null
    }
  }

  async function deleteComment(thread, comment) {
    try {
      await service.deleteComment(comment.id)
    } catch (error) {
      notifyIf(error, 'docs')
      return
    }
    deletedCommentIds.add(comment.id)
    const comments = thread.comments.filter((c) => c.id !== comment.id)
    // The last comment takes the thread with it.
    if (comments.length === 0) {
      remove(thread.id)
    } else {
      upsert({ ...thread, comments })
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
    extension,
    load,
    startThread,
    cancelDraft,
    createThread,
    reply,
    editComment,
    setResolved,
    deleteComment,
    open,
    isOnPage,
    sortByPosition,
    upsert,
    remove,
  }
}
