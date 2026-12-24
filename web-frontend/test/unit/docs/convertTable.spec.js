import { describe, expect, test } from 'vitest'
import { getSchema } from '@tiptap/core'
import { TableKit } from '@tiptap/extension-table'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import {
  headingAbove,
  tableToRows,
} from '@baserow/modules/docs/editor/convertTable'

const schema = getSchema([...createRichTextContentExtensions(), TableKit])

const cell = (type, text) => ({
  type,
  content: [
    { type: 'paragraph', content: text ? [{ type: 'text', text }] : [] },
  ],
})
const row = (type, ...texts) => ({
  type: 'tableRow',
  content: texts.map((text) => cell(type, text)),
})
const table = (...rows) => schema.nodeFromJSON({ type: 'table', content: rows })
const numbered = (n) => `Column ${n}`

describe('tableToRows', () => {
  test('names fields from the header row, unique and never empty', () => {
    const node = table(
      row('tableHeader', 'Name', '', 'Name', 'Name 2'),
      row('tableCell', 'Milk', '2', ' Dairy ', 'x')
    )

    expect(tableToRows(node, numbered)).toEqual([
      ['Name', 'Column 2', 'Name 3', 'Name 2'],
      ['Milk', '2', 'Dairy', 'x'],
    ])
  })

  test('renames the names Baserow reserves', () => {
    const node = table(
      row('tableHeader', 'id', 'order'),
      row('tableCell', '1', '2')
    )

    expect(tableToRows(node, numbered)[0]).toEqual(['id 2', 'order 2'])
  })

  test('keeps the first row as data with only a header column', () => {
    const node = table({
      type: 'tableRow',
      content: [cell('tableHeader', 'Milk'), cell('tableCell', 'Dairy')],
    })

    expect(tableToRows(node, numbered)).toEqual([
      ['Column 1', 'Column 2'],
      ['Milk', 'Dairy'],
    ])
  })

  test('keeps every row as data without a header row', () => {
    const node = table(
      row('tableCell', 'Milk', 'Dairy'),
      row('tableCell', '', '')
    )

    expect(tableToRows(node, numbered)).toEqual([
      ['Column 1', 'Column 2'],
      ['Milk', 'Dairy'],
      ['', ''],
    ])
  })
})

test('headingAbove names the table after the heading right before it', () => {
  const doc = schema.nodeFromJSON({
    type: 'doc',
    content: [
      {
        type: 'heading',
        attrs: { level: 2 },
        content: [{ type: 'text', text: 'Who' }],
      },
      table(row('tableCell', 'a')).toJSON(),
      { type: 'paragraph', content: [{ type: 'text', text: 'Between' }] },
      table(row('tableCell', 'b')).toJSON(),
    ],
  })
  const positions = []
  doc.forEach((node, offset) => {
    if (node.type.name === 'table') positions.push(offset)
  })

  expect(headingAbove(doc, positions[0])).toBe('Who')
  // A paragraph sits between the heading and the second table.
  expect(headingAbove(doc, positions[1])).toBe('')
})
