import { describe, expect, test } from 'vitest'
import { getSchema } from '@tiptap/core'
import { EditorState } from '@tiptap/pm/state'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import { Callout } from '@baserow/modules/docs/editor/callout'
import { DocsCodeBlock } from '@baserow/modules/docs/editor/codeBlock'
import {
  Toggle,
  ToggleContent,
  ToggleSummary,
} from '@baserow/modules/docs/editor/toggle'
import {
  duplicateBlock,
  turnInto,
} from '@baserow/modules/docs/editor/blockActions'

const schema = getSchema([
  ...createRichTextContentExtensions().filter((e) => e.name !== 'codeBlock'),
  DocsCodeBlock,
  Callout,
  Toggle,
  ToggleSummary,
  ToggleContent,
])

const p = (text, marks) => ({
  type: 'paragraph',
  content: text ? [{ type: 'text', text, ...(marks && { marks }) }] : [],
})
const stateOf = (...content) =>
  EditorState.create({
    doc: schema.nodeFromJSON({ type: 'doc', content }),
  })
const json = (tr) => tr.doc.toJSON().content

describe('turnInto', () => {
  test('keeps the text and formatting of each line', () => {
    const state = stateOf({
      type: 'bulletList',
      content: [
        { type: 'listItem', content: [p('One', [{ type: 'bold' }])] },
        { type: 'listItem', content: [p('Two')] },
      ],
    })
    expect(json(turnInto(state, 0, 'heading2'))).toEqual([
      {
        type: 'heading',
        attrs: { level: 2 },
        content: [{ type: 'text', text: 'One', marks: [{ type: 'bold' }] }],
      },
      { type: 'heading', attrs: { level: 2 }, content: [p('Two').content[0]] },
    ])
  })

  test('makes the first line of a block the toggle line', () => {
    const state = stateOf({ type: 'callout', content: [p('Title'), p('Body')] })
    expect(json(turnInto(state, 0, 'toggle'))).toEqual([
      {
        type: 'toggle',
        content: [
          { type: 'toggleSummary', content: p('Title').content },
          { type: 'toggleContent', content: [p('Body')] },
        ],
      },
    ])
  })

  test('joins lines into code without formatting, and splits them back', () => {
    const state = stateOf({
      type: 'blockquote',
      content: [p('a = 1', [{ type: 'italic' }]), p('b = 2')],
    })
    const code = turnInto(state, 0, 'codeBlock')
    expect(code.doc.firstChild.type.name).toBe('codeBlock')
    expect(code.doc.firstChild.textContent).toBe('a = 1\nb = 2')

    const back = turnInto(EditorState.create({ doc: code.doc }), 0, 'taskList')
    expect(
      back.doc.firstChild.content.content.map((item) => item.textContent)
    ).toEqual(['a = 1', 'b = 2'])
  })

  test('refuses blocks that have no text to turn, like a divider', () => {
    const state = stateOf({ type: 'horizontalRule' }, p('x'))
    expect(turnInto(state, 0, 'paragraph')).toBeNull()
  })
})

test('duplicateBlock adds a copy right after the block', () => {
  const state = stateOf(p('One'), p('Two'))
  expect(json(duplicateBlock(state, 0))).toEqual([p('One'), p('One'), p('Two')])
})
