import * as Y from 'yjs'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { DocsPageSync } from '@baserow/modules/docs/utils/pageSync'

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
})
