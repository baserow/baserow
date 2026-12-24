import { afterEach, describe, expect, test } from 'vitest'
import { Editor } from '@tiptap/core'
import { Collaboration } from '@tiptap/extension-collaboration'
import { TextSelection } from '@tiptap/pm/state'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { useNuxtApp } from '#imports'
import { defineComponent, ref } from 'vue'
import * as Y from 'yjs'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import {
  getSelectionAnchor,
  resolveAnchor,
} from '@baserow/modules/docs/editor/comments'
import {
  registerCommentRealtimeEvents,
  useDocsComments,
} from '@baserow/modules/docs/utils/comments'

let editor = null

afterEach(() => {
  editor?.destroy()
  editor = null
})

// An editor on a shared document, with `text` as its only paragraph.
function createEditor(text) {
  const doc = new Y.Doc()
  const paragraph = new Y.XmlElement('paragraph')
  paragraph.insert(0, [new Y.XmlText(text)])
  doc.getXmlFragment('default').insert(0, [paragraph])
  editor = new Editor({
    element: document.createElement('div'),
    extensions: [
      ...createRichTextContentExtensions(),
      Collaboration.configure({ document: doc }),
    ],
  })
  const ytext = paragraph.get(0)
  return { editor, ytext }
}

function select(text) {
  const start = editor.state.doc.textContent.indexOf(text) + 1
  editor.view.dispatch(
    editor.state.tr.setSelection(
      TextSelection.create(editor.state.doc, start, start + text.length)
    )
  )
}

const commented = (anchor) => {
  const range = resolveAnchor(editor.state, anchor)
  return range && editor.state.doc.textBetween(range.from, range.to)
}

describe('comment anchors', () => {
  test('stay on their text when someone else edits before it', () => {
    const { ytext } = createEditor('Ship the beta on Friday')
    select('beta')
    const { anchor, quote } = getSelectionAnchor(editor.state)
    expect(quote).toBe('beta')

    // Another person's edit, arriving through Yjs.
    ytext.insert(0, 'Please ')

    expect(editor.state.doc.textContent).toBe('Please Ship the beta on Friday')
    expect(commented(anchor)).toBe('beta')

    // Text typed right before or right after the word stays out of it.
    const at = 'Please Ship the '.length
    ytext.insert(at + 'beta'.length, '!')
    ytext.insert(at, 'new ')
    expect(editor.state.doc.textContent).toBe(
      'Please Ship the new beta! on Friday'
    )
    expect(commented(anchor)).toBe('beta')
  })

  test('point at nothing once their text is deleted', () => {
    const { ytext } = createEditor('Ship the beta on Friday')
    select('beta')
    const { anchor } = getSelectionAnchor(editor.state)

    ytext.delete('Ship the '.length, 'beta '.length)

    expect(commented(anchor)).toBeNull()
  })

  test('quote long text without cutting an emoji in half', () => {
    createEditor(`${'x'.repeat(999)}🎉 and more`)
    editor.commands.selectAll()
    expect(getSelectionAnchor(editor.state).quote).toBe('x'.repeat(999))
  })

  test('need selected text', () => {
    createEditor('Ship the beta')
    expect(getSelectionAnchor(editor.state)).toBeNull()
    expect(resolveAnchor(editor.state, 'not json')).toBeNull()
  })
})

test('changes that arrive while the threads load are kept', async () => {
  let receive
  registerCommentRealtimeEvents({
    registerEvent: (name, handler) => {
      receive = (thread) => handler(null, { page_id: 1, thread })
    },
  })
  const thread = (id, second, ...comments) => ({
    id,
    updated_on: `2026-01-01T10:00:0${second}Z`,
    comments: comments.map((comment) => ({ id: comment })),
  })
  let respond
  let comments
  const wrapper = await mountSuspended(
    defineComponent({
      setup() {
        useNuxtApp().$client.get = () =>
          new Promise((resolve) => {
            respond = (data) => resolve({ data })
          })
        comments = useDocsComments({ page: { id: 1 }, editor: ref(null) })
        return () => null
      },
    })
  )
  const shown = () =>
    comments.threads.value.map((t) => [t.id, t.comments.map((c) => c.id)])

  receive(thread(4, 1, 9))
  const loading = comments.load()
  // The server read the threads before the reply and the second thread.
  receive(thread(5, 3, 10, 11))
  receive(thread(6, 4, 12))
  respond([thread(5, 2, 10)])
  await loading
  // Thread 4 was known before loading and is gone on the server.
  expect(shown()).toEqual([
    [5, [10, 11]],
    [6, [12]],
  ])
  wrapper.unmount()
})

test('threads follow the newest change, whatever order changes arrive in', async () => {
  let receive
  registerCommentRealtimeEvents({
    registerEvent: (name, handler) => {
      receive = (second, ...ids) =>
        handler(null, {
          page_id: 1,
          thread: {
            id: 5,
            updated_on: `2026-01-01T10:00:0${second}Z`,
            comments: ids.map((id) => ({ id })),
          },
        })
    },
  })
  let comments
  const wrapper = await mountSuspended(
    defineComponent({
      setup() {
        comments = useDocsComments({ page: { id: 1 }, editor: ref(null) })
        return () => null
      },
    })
  )
  const shown = () =>
    comments.threads.value.map((t) => t.comments.map((c) => c.id))

  receive(1, 10)
  comments.activeId.value = 5
  // Someone replies while the first comment is being deleted.
  receive(3, 11)
  receive(2, 10, 11)
  expect(shown()).toEqual([[11]])

  // The last comment takes the thread with it, and a late copy doesn't bring
  // it back.
  receive(5)
  receive(4, 11)
  expect(shown()).toEqual([])
  expect(comments.activeId.value).toBeNull()

  // Restored from the trash.
  receive(6, 11)
  expect(shown()).toEqual([[11]])
  wrapper.unmount()
})
