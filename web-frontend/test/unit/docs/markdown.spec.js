import { describe, expect, test } from 'vitest'

import {
  markdownFileName,
  pageJSONToMarkdown,
} from '@baserow/modules/docs/utils/markdown'

const i18n = {
  t: (key) =>
    ({
      'docsPageLink.deleted': 'Deleted page',
      'docsPageEditor.untitled': 'Untitled',
    })[key] ?? key,
}
const pages = [{ id: 2, docs_id: 1, title: 'Plan [v2]' }]
const options = {
  i18n,
  getPages: () => pages,
  getPageUrl: (page) => `https://baserow.test/docs/1/page/${page.id}`,
}

const text = (value, marks) => ({ type: 'text', text: value, marks })
const paragraph = (...content) => ({ type: 'paragraph', content })
const cell = (type, value) => ({ type, content: [paragraph(text(value))] })

describe('pageJSONToMarkdown', () => {
  test('writes every docs block as Markdown', () => {
    const doc = {
      type: 'doc',
      content: [
        { type: 'heading', attrs: { level: 1 }, content: [text('Title')] },
        paragraph(
          text('Hi '),
          { type: 'mention', attrs: { id: '3', label: 'Ann' } },
          text(', see '),
          { type: 'pageLink', attrs: { pageId: 2 } },
          text(' and '),
          { type: 'pageLink', attrs: { pageId: 9 } },
          text(' bold', [{ type: 'bold' }, { type: 'textColor' }])
        ),
        {
          type: 'taskList',
          content: [
            {
              type: 'taskItem',
              attrs: { checked: true },
              content: [paragraph(text('Done'))],
            },
            {
              type: 'taskItem',
              attrs: { checked: false },
              content: [paragraph(text('Todo'))],
            },
          ],
        },
        {
          type: 'codeBlock',
          attrs: { language: 'js' },
          content: [text('const a = 1')],
        },
        {
          type: 'table',
          content: [
            {
              type: 'tableRow',
              content: [cell('tableHeader', 'A'), cell('tableHeader', 'B')],
            },
            {
              type: 'tableRow',
              content: [cell('tableCell', '1'), cell('tableCell', '2')],
            },
          ],
        },
        {
          type: 'docsImage',
          attrs: {
            src: 'https://media.test/user_files/a b.png',
            alt: 'Photo',
            caption: 'A caption',
          },
        },
        // Blocks without Markdown keep their text.
        {
          type: 'callout',
          content: [paragraph(text('Inside a callout'))],
        },
        { type: 'toggleSummary', content: [text('Summary')] },
        { type: 'databaseView', attrs: { viewId: 1 } },
      ],
    }

    expect(pageJSONToMarkdown(doc, options)).toBe(
      [
        '# Title',
        '',
        'Hi @Ann, see [Plan \\[v2\\]](https://baserow.test/docs/1/page/2) and Deleted page **bold**',
        '',
        '- [x] Done',
        '- [ ] Todo',
        '',
        '```js',
        'const a = 1',
        '```',
        '',
        // The table's own Markdown pads its cells and blank lines.
        '',
        '| A   | B   |',
        '| --- | --- |',
        '| 1   | 2   |',
        '',
        '',
        '![Photo](https://media.test/user_files/a%20b.png)',
        '',
        '*A caption*',
        '',
        'Inside a callout',
        '',
        'Summary',
        '',
      ].join('\n')
    )
  })

  test('names the file after the page', () => {
    expect(markdownFileName('Notes: a/b')).toBe('Notes a b.md')
    expect(markdownFileName('')).toBe('Untitled.md')
  })
})
