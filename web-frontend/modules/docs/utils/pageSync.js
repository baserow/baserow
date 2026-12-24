import * as Y from 'yjs'
import { reactive } from 'vue'

import DocsService from '@baserow/modules/docs/services/docs'

const REMOTE = 'remote'
const FLUSH_DELAY_MS = 250
const RETRY_DELAY_MS = 2000

// The pages open in this browser, by id, so realtime events can reach them.
const openPages = new Map()

const toBase64 = (bytes) => {
  let binary = ''
  for (const byte of bytes) {
    binary += String.fromCharCode(byte)
  }
  return btoa(binary)
}

const fromBase64 = (value) =>
  Uint8Array.from(atob(value), (char) => char.charCodeAt(0))

/**
 * Keeps the Yjs document of one page in sync with the backend. Local edits are
 * batched and posted as one update; the backend merges them and passes them on
 * to everyone else who has the docs open. Yjs updates can be applied in any
 * order and more than once, so an update that fails is simply sent again.
 */
export class DocsPageSync {
  constructor(client, pageId, docsId) {
    this.service = DocsService(client)
    this.pageId = pageId
    this.docsId = docsId
    this.doc = new Y.Doc()
    this.pending = []
    this.flushTimeout = null
    this.inFlight = null
    // The update the running request sends.
    this.sending = null
    this.refused = false
    // A read-only page never sends anything, even when the editor changes the
    // document on its own, like dropping blocks it doesn't know.
    this.readOnly = false
    // Called with the error when the backend refuses an update.
    this.onError = null
    // Called when `hasUnsavedChanges` may have changed.
    this.onChange = null
    this.destroyed = false
    // The current URL of each image file on the page, by file name. Reactive,
    // so images added by others show once the page is fetched again.
    this.imageUrls = reactive({})
    // Whether the saved content is in `doc`, so it shows the whole page.
    this.loaded = false
    this.onUpdate = (update, origin) => {
      if (origin !== REMOTE && !this.readOnly) {
        this.pending.push(update)
        this.scheduleFlush(FLUSH_DELAY_MS)
        this.onChange?.()
      }
    }
    this.doc.on('update', this.onUpdate)
  }

  /**
   * Fetches the saved state of the page and merges it into the local document.
   * Also used after a reconnect to catch up on edits missed while offline.
   */
  async load() {
    // Realtime events reach the page from here on. Not on creation, which
    // also runs in a server render that never destroys it.
    if (!this.destroyed) openPages.set(this.pageId, this)
    const { data } = await this.service.getContent(this.pageId)
    Object.assign(this.imageUrls, data.image_urls)
    if (data.content && !this.destroyed) {
      Y.applyUpdate(this.doc, fromBase64(data.content), REMOTE)
    }
    this.loaded = true
  }

  applyRemoteUpdate(update) {
    Y.applyUpdate(this.doc, fromBase64(update), REMOTE)
  }

  scheduleFlush(delay) {
    if (this.flushTimeout === null) {
      this.flushTimeout = setTimeout(() => {
        this.flushTimeout = null
        this.flush()
      }, delay)
    }
  }

  /**
   * Sends the pending edits. While a send is running, it also sends edits
   * typed in the meantime, so calling this again just waits for it.
   */
  flush(keepalive = false) {
    if (!this.inFlight && !this.refused && this.pending.length > 0) {
      this.track(this.send(keepalive))
    }
    return this.inFlight ?? Promise.resolve()
  }

  // Makes `promise` the running request, so the next send waits for it.
  track(promise) {
    const tracked = promise.finally(() => {
      if (this.inFlight === tracked) {
        this.inFlight = null
        // Edits typed while it ran waited for it.
        if (this.pending.length > 0) {
          this.scheduleFlush(FLUSH_DELAY_MS)
        }
      }
      this.onChange?.()
    })
    this.inFlight = tracked
    this.onChange?.()
  }

  /**
   * Sends the pending edits right away in a request that outlives the tab, for
   * when the tab is hidden or closed before the next batch is sent.
   */
  flushBeforeLeaving() {
    clearTimeout(this.flushTimeout)
    this.flushTimeout = null
    // Hiding and closing a tab both call this, so the second call has
    // nothing new to send.
    if (
      this.refused ||
      (this.pending.length === 0 &&
        (!this.sending || this.sending === this.resent))
    ) {
      return
    }
    if (!this.sending) {
      this.flush(true)
      return
    }
    // The running request may be cancelled when the tab closes, and the send
    // only picks up newer edits after it. Updates can be applied twice, so
    // its update goes out again along with them.
    // The next send waits for both requests, so its edits, which build on
    // these, never arrive first.
    this.resent = this.sending
    const update = Y.mergeUpdates([this.sending, ...this.pending])
    this.pending = []
    const running = this.inFlight
    this.track(
      Promise.all([running, this.post(update, true, false)]).then(() => {})
    )
  }

  async send(keepalive = false) {
    while (this.pending.length > 0) {
      const update = Y.mergeUpdates(this.pending)
      this.pending = []
      if (!(await this.post(update, keepalive))) {
        return
      }
      // Batches the next edits, unless the page is closing.
      if (!this.destroyed) {
        if (this.pending.length > 0) {
          this.scheduleFlush(FLUSH_DELAY_MS)
        }
        return
      }
    }
  }

  /** Sends one update, and returns whether it was saved. */
  async post(update, keepalive = false, trackSending = true) {
    if (trackSending) {
      this.sending = update
    }
    try {
      await this.service.sendUpdate(this.pageId, toBase64(update), keepalive)
      this.resynced = false
      return true
    } catch (error) {
      this.pending.unshift(update)
      const status = error.response?.status
      // The backend misses an edit this one builds on, for example one sent
      // by a request that hasn't finished. The whole page carries every edit,
      // so it's sent once instead.
      if (status === 409 && !this.resynced) {
        this.resynced = true
        this.pending = [Y.encodeStateAsUpdate(this.doc)]
        this.scheduleFlush(FLUSH_DELAY_MS)
        return false
      }
      // Throttled or timed out requests succeed when sent again later.
      if (status >= 400 && status < 500 && ![408, 429].includes(status)) {
        // Sending it again would fail the same way, for example after the
        // page was deleted, access was removed or the edit was too large.
        // Later edits build on this one, so sending stops until the page
        // is reloaded.
        this.refused = true
        this.onError?.(error)
      } else {
        this.scheduleFlush(RETRY_DELAY_MS)
      }
      return false
    } finally {
      if (trackSending) {
        this.sending = null
      }
    }
  }

  /** Drops the edits that weren't saved, before reloading the page. */
  discard() {
    this.pending = []
  }

  get hasUnsavedChanges() {
    return this.pending.length > 0 || !!this.inFlight
  }

  /**
   * Sends what is left and stops listening. A save that fails keeps being
   * retried after the page closes, so leaving a page right after typing loses
   * nothing.
   */
  async destroy() {
    this.destroyed = true
    clearTimeout(this.flushTimeout)
    this.flushTimeout = null
    openPages.delete(this.pageId)
    this.doc.off('update', this.onUpdate)
    await this.flush()
    this.doc.destroy()
  }
}

/**
 * @return The sync of the page if it's open in this browser. Its document has
 *   edits that may not be saved yet.
 */
export const getOpenPageSync = (pageId) => openPages.get(pageId)

export const registerRealtimeEvents = (realtime) => {
  realtime.registerEvent('docs_page_content_updated', (context, data) => {
    openPages.get(data.page_id)?.applyRemoteUpdate(data.update)
  })
  // Sent after the socket (re)subscribes to a docs, for example after a lost
  // connection. Edits made by others in the meantime are fetched again.
  realtime.registerEvent('page_add', (context, data) => {
    if (data.page !== 'docs') {
      return
    }
    for (const sync of openPages.values()) {
      if (sync.docsId === data.parameters?.docs_id) {
        sync.load().catch(() => {})
      }
    }
  })
}
