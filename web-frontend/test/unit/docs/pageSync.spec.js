import * as Y from 'yjs'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  DocsPageSync,
  registerRealtimeEvents,
} from '@baserow/modules/docs/utils/pageSync'

const decode = (content) =>
  Uint8Array.from(atob(content), (char) => char.charCodeAt(0))

describe('DocsPageSync', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  test('retries a failed save and keeps edits typed in the meantime', async () => {
    const sent = []
    let fail = true
    const client = {
      post: vi.fn((url, { content }) => {
        if (fail) {
          fail = false
          return Promise.reject(new Error('Network error'))
        }
        sent.push(decode(content))
        return Promise.resolve({ data: {} })
      }),
    }
    const sync = new DocsPageSync(client, 1)
    const text = sync.doc.getText('t')

    text.insert(0, 'Hello')
    await vi.advanceTimersByTimeAsync(300)
    expect(client.post).toHaveBeenCalledTimes(1)
    expect(sent).toHaveLength(0)

    // Typed while the first save is waiting to be retried.
    text.insert(5, ' world')
    await vi.advanceTimersByTimeAsync(3000)

    const saved = new Y.Doc()
    sent.forEach((update) => Y.applyUpdate(saved, update))
    expect(saved.getText('t').toString()).toBe('Hello world')
    expect(sync.hasUnsavedChanges).toBe(false)
  })

  test('sends edits typed during a save when the page is closed', async () => {
    const sent = []
    let resolveFirst
    const client = {
      post: vi.fn((url, { content }) => {
        sent.push(decode(content))
        if (sent.length === 1) {
          return new Promise((resolve) => (resolveFirst = resolve))
        }
        return Promise.resolve({ data: {} })
      }),
    }
    const sync = new DocsPageSync(client, 3)
    const text = sync.doc.getText('t')

    text.insert(0, 'Hello')
    await vi.advanceTimersByTimeAsync(300)
    // Typed while the first save is still running, then the page closes.
    text.insert(5, ' world')
    const closed = sync.destroy()
    resolveFirst({ data: {} })
    await closed

    const saved = new Y.Doc()
    sent.forEach((update) => Y.applyUpdate(saved, update))
    expect(saved.getText('t').toString()).toBe('Hello world')
  })

  test('retries the last save after the page is closed', async () => {
    const sent = []
    let fail = true
    const client = {
      post: vi.fn((url, { content }) => {
        if (fail) {
          fail = false
          return Promise.reject(new Error('Network error'))
        }
        sent.push(decode(content))
        return Promise.resolve({ data: {} })
      }),
    }
    const sync = new DocsPageSync(client, 4)
    sync.doc.getText('t').insert(0, 'Hello')

    await sync.destroy()
    expect(sent).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(3000)

    const saved = new Y.Doc()
    sent.forEach((update) => Y.applyUpdate(saved, update))
    expect(saved.getText('t').toString()).toBe('Hello')
  })

  test('stops sending after the backend refuses an edit', async () => {
    const error = Object.assign(new Error('Too large'), {
      response: { status: 400 },
    })
    const client = { post: vi.fn(() => Promise.reject(error)) }
    const sync = new DocsPageSync(client, 5)
    sync.onError = vi.fn()
    const text = sync.doc.getText('t')

    text.insert(0, 'Huge paste')
    await vi.advanceTimersByTimeAsync(300)
    // Later edits build on the refused one, so they aren't sent either.
    text.insert(0, 'More')
    await vi.advanceTimersByTimeAsync(3000)

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(sync.onError).toHaveBeenCalledWith(error)
  })

  test('sends the whole page once when the backend misses an edit', async () => {
    const outOfSync = Object.assign(new Error('Out of sync'), {
      response: { status: 409 },
    })
    const client = {
      post: vi
        .fn()
        .mockRejectedValueOnce(outOfSync)
        .mockResolvedValue({ data: {} }),
    }
    const sync = new DocsPageSync(client, 7)
    sync.onError = vi.fn()
    const text = sync.doc.getText('t')
    text.insert(0, 'Earlier')
    await vi.advanceTimersByTimeAsync(300)
    text.insert(7, ' later')
    await vi.advanceTimersByTimeAsync(3000)

    // The retry carries the whole page, so the backend has every edit.
    const retried = new Y.Doc()
    const body = client.post.mock.calls.at(-1)[1].content
    Y.applyUpdate(
      retried,
      Uint8Array.from(atob(body), (c) => c.charCodeAt(0))
    )
    expect(retried.getText('t').toString()).toBe('Earlier later')
    expect(sync.onError).not.toHaveBeenCalled()
    expect(sync.hasUnsavedChanges).toBe(false)
  })

  test('sends a throttled edit again later', async () => {
    const throttled = Object.assign(new Error('Throttled'), {
      response: { status: 429 },
    })
    const client = {
      post: vi
        .fn()
        .mockRejectedValueOnce(throttled)
        .mockResolvedValue({ data: {} }),
    }
    const sync = new DocsPageSync(client, 6)
    sync.onError = vi.fn()

    sync.doc.getText('t').insert(0, 'Fast typing')
    await vi.advanceTimersByTimeAsync(10000)

    expect(client.post).toHaveBeenCalledTimes(2)
    expect(sync.onError).not.toHaveBeenCalled()
    expect(sync.hasUnsavedChanges).toBe(false)
  })

  test('never sends when the page is read-only', async () => {
    const client = { post: vi.fn(() => Promise.resolve({ data: {} })) }
    const sync = new DocsPageSync(client, 7)
    sync.readOnly = true

    // Like the editor dropping blocks it doesn't know when it opens the page.
    sync.doc.getText('t').insert(0, 'Changed')
    await vi.advanceTimersByTimeAsync(3000)
    sync.flushBeforeLeaving()
    await sync.destroy()

    expect(client.post).not.toHaveBeenCalled()
    expect(sync.hasUnsavedChanges).toBe(false)
  })

  test('does not send edits that came from someone else', async () => {
    const client = { post: vi.fn(() => Promise.resolve({ data: {} })) }
    const sync = new DocsPageSync(client, 2)
    const other = new Y.Doc()
    other.getText('t').insert(0, 'Remote')
    const update = Y.encodeStateAsUpdate(other)

    sync.applyRemoteUpdate(btoa(String.fromCharCode(...update)))
    await vi.advanceTimersByTimeAsync(300)

    expect(sync.doc.getText('t').toString()).toBe('Remote')
    expect(client.post).not.toHaveBeenCalled()
  })

  test('fetches again only the open pages of the docs that resubscribed', async () => {
    const events = {}
    registerRealtimeEvents({
      registerEvent: (type, callback) => (events[type] = callback),
    })
    const client = {
      get: vi.fn(() => Promise.resolve({ data: { content: '' } })),
    }
    const here = new DocsPageSync(client, 10, 1)
    const elsewhere = new DocsPageSync(client, 20, 2)
    await here.load()
    await elsewhere.load()
    client.get.mockClear()

    events.page_add({}, { page: 'docs', parameters: { docs_id: 1 } })

    expect(client.get.mock.calls.map(([url]) => url)).toEqual([
      expect.stringContaining('/pages/10/'),
    ])
    await here.destroy()
    await elsewhere.destroy()
  })
})
