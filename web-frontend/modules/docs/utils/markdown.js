import * as Y from 'yjs'
import { yXmlFragmentToProsemirrorJSON } from '@tiptap/y-tiptap'
import { MarkdownManager } from '@tiptap/markdown'
import { TableKit } from '@tiptap/extension-table'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import { DocsImageNode } from '@baserow/modules/docs/editor/docsImage'
import {
  findLinkedPage,
  pageTitle,
} from '@baserow/modules/docs/editor/pageLink'

/**
 * Rewrites a page's content into nodes the Markdown manager can write. Blocks
 * it has no Markdown for, like database views or blocks of newer versions,
 * become their text: a block of blocks keeps its children, a block of text
 * becomes a paragraph, and blocks without text are left out.
 */
// Written by the table they're in, so they have no Markdown of their own.
const TABLE_PARTS = ['tableRow', 'tableHeader', 'tableCell']

function toWritable(nodes, manager, inTextblock, options) {
  const canWrite = (type) =>
    type === 'text' ||
    TABLE_PARTS.includes(type) ||
    manager.getHandlersForNodeType(type).length > 0
  return (nodes ?? []).flatMap((node) => {
    if (node.type === 'mention') {
      const label = node.attrs?.label ?? node.attrs?.id ?? ''
      return [{ type: 'text', text: `@${label}`, marks: node.marks }]
    }
    if (node.type === 'pageLink') {
      // A link to the page in Baserow, or the text "Deleted page".
      const page = findLinkedPage(options.getPages(), node.attrs?.pageId)
      const href = page && options.getPageUrl(page)
      const link = href ? [{ type: 'link', attrs: { href } }] : []
      return [
        {
          type: 'text',
          text: pageTitle(options.i18n, page),
          marks: [...(node.marks ?? []), ...link],
        },
      ]
    }
    const marks = node.marks?.filter((mark) => canWrite(mark.type))
    const hasText = (node.content ?? []).some(
      (child) => child.type === 'text' || child.type === 'hardBreak'
    )
    const content = node.content
      ? toWritable(node.content, manager, hasText, options)
      : undefined
    if (canWrite(node.type)) {
      return [{ ...node, marks, content }]
    }
    if (!content?.length) return []
    if (inTextblock || !hasText) return content
    return [{ type: 'paragraph', content }]
  })
}

/**
 * @param json The ProseMirror JSON of a page.
 * @param options.i18n Translates the titles of links to deleted pages.
 * @param options.getPages Returns the pages links can point at.
 * @param options.getPageUrl Returns the URL a link to a page gets.
 * @param options.imageUrls The current URL of each image file, by file name.
 * @return The page as Markdown.
 */
export function pageJSONToMarkdown(json, options) {
  const manager = new MarkdownManager({
    extensions: [...createRichTextContentExtensions(), TableKit, DocsImageNode],
  })
  const content = toWritable(
    withImageUrls(json.content, options.imageUrls ?? {}),
    manager,
    false,
    options
  )
  return `${manager.serialize({ type: 'doc', content }).trim()}\n`
}

// Points images at their current URLs, since a stored one can expire.
function withImageUrls(nodes = [], imageUrls) {
  return nodes.map((node) => ({
    ...node,
    ...(node.type === 'docsImage' && imageUrls[node.attrs?.userFileName]
      ? { attrs: { ...node.attrs, src: imageUrls[node.attrs.userFileName] } }
      : {}),
    ...(node.content
      ? { content: withImageUrls(node.content, imageUrls) }
      : {}),
  }))
}

/**
 * @param content The saved Yjs state of a page, base64 encoded as the content
 *   endpoint returns it.
 * @return The ProseMirror JSON of the page.
 */
export function pageContentToJSON(content) {
  const doc = new Y.Doc()
  if (content) {
    Y.applyUpdate(
      doc,
      Uint8Array.from(atob(content), (char) => char.charCodeAt(0))
    )
  }
  return pageDocToJSON(doc)
}

/**
 * @param doc The Yjs document of a page.
 * @return The ProseMirror JSON of the page.
 */
export const pageDocToJSON = (doc) =>
  yXmlFragmentToProsemirrorJSON(doc.getXmlFragment('default'))

/**
 * @return A file name for the page's Markdown, its title without characters
 *   file systems refuse.
 */
export const markdownFileName = (title) =>
  `${(title || '').replace(/[\\/:*?"<>|\s]+/g, ' ').trim() || 'Untitled'}.md`
