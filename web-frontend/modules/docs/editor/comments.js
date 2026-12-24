import { Extension } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import {
  absolutePositionToRelativePosition,
  relativePositionToAbsolutePosition,
  ySyncPluginKey,
} from '@tiptap/y-tiptap'
import * as Y from 'yjs'

import {
  decodePosition,
  encodePosition,
  getSyncState,
} from '@baserow/modules/docs/editor/yPositions'

export const docsCommentsPluginKey = new PluginKey('docsComments')

// The commented text shown with the thread, cut like Notion's quote.
const MAX_QUOTE_LENGTH = 1000

/**
 * The selected text as a comment anchor: its start and end as Yjs relative
 * positions, so the comment stays on that text while others edit around it.
 * Stored on the thread, not in the page, so people who can only comment can
 * comment on text too.
 *
 * @return `{ anchor, quote }`, or null when no text is selected.
 */
export function getSelectionAnchor(state) {
  const ystate = getSyncState(state)
  const { from, to, empty } = state.selection
  if (!ystate || empty) return null
  const quote = state.doc.textBetween(from, to, ' ', ' ').trim()
  if (!quote) return null
  const { type, mapping } = ystate.binding
  const relative = (pos) =>
    absolutePositionToRelativePosition(pos, type, mapping)
  // y-tiptap ties a position to the character before it. That suits the end,
  // but the start is tied to the first commented character instead, so text
  // typed right before the comment stays out of it.
  const start = relative(from)
  const absoluteStart = Y.createAbsolutePositionFromRelativePosition(
    start,
    ystate.doc
  )
  const startAfter = absoluteStart
    ? Y.createRelativePositionFromTypeIndex(
        absoluteStart.type,
        absoluteStart.index,
        0
      )
    : start
  return {
    anchor: JSON.stringify({
      from: encodePosition(startAfter),
      to: encodePosition(relative(to)),
    }),
    // Without half an emoji at the end, which the API refuses.
    quote: quote.slice(0, MAX_QUOTE_LENGTH).replace(/[\uD800-\uDBFF]$/, ''),
  }
}

/**
 * @return The `{ from, to }` editor range an anchor points at, or null when
 *   its text was deleted.
 */
export function resolveAnchor(state, anchor) {
  const ystate = getSyncState(state)
  if (!ystate || !anchor) return null
  let encoded
  try {
    encoded = JSON.parse(anchor)
  } catch {
    return null
  }
  const { doc, type, binding } = ystate
  const toAbsolute = (value) => {
    const relative = typeof value === 'string' && decodePosition(value)
    return relative
      ? relativePositionToAbsolutePosition(doc, type, relative, binding.mapping)
      : null
  }
  const from = toAbsolute(encoded?.from)
  const to = toAbsolute(encoded?.to)
  if (typeof from !== 'number' || typeof to !== 'number' || from >= to) {
    return null
  }
  const max = state.doc.content.size
  return { from: Math.min(from, max), to: Math.min(to, max) }
}

function createDecorations(state, threads, activeId) {
  const decorations = []
  for (const thread of threads) {
    const range = resolveAnchor(state, thread.anchor)
    if (!range) continue
    const active = thread.id === activeId
    decorations.push(
      Decoration.inline(
        range.from,
        range.to,
        {
          class: `docs-comment${active ? ' docs-comment--active' : ''}`,
          'data-comment-thread': String(thread.id),
        },
        { threadId: thread.id, inclusiveStart: false, inclusiveEnd: false }
      )
    )
  }
  return DecorationSet.create(state.doc, decorations)
}

/**
 * Asks the comment highlights to be drawn again, after the threads or the
 * open one changed.
 */
export function refreshComments(editor) {
  if (editor && !editor.isDestroyed) {
    editor.view.dispatch(editor.state.tr.setMeta(docsCommentsPluginKey, true))
  }
}

/**
 * Highlights the text that open comment threads are on. Clicking it opens the
 * thread. `getThreads` returns `{ id, anchor }` for the threads to show, the
 * one being written included, and `getActiveId` the open thread's id.
 * Mod-Shift-M calls `onComment`, like in Notion.
 */
export const DocsComments = Extension.create({
  name: 'docsComments',

  addOptions() {
    return {
      getThreads: () => [],
      getActiveId: () => null,
      onOpen: () => {},
      onComment: () => false,
    }
  },

  addKeyboardShortcuts() {
    return { 'Mod-Shift-m': () => this.options.onComment() }
  },

  addProseMirrorPlugins() {
    const { getThreads, getActiveId, onOpen } = this.options
    return [
      new Plugin({
        key: docsCommentsPluginKey,
        state: {
          init: () => DecorationSet.empty,
          apply(tr, decorations, oldState, newState) {
            // Remote edits move the text the anchors point at. Local edits
            // haven't reached Yjs yet, so their highlights are mapped instead.
            if (
              tr.getMeta(docsCommentsPluginKey) ||
              ySyncPluginKey.getState(newState)?.isChangeOrigin
            ) {
              return createDecorations(newState, getThreads(), getActiveId())
            }
            return tr.docChanged
              ? decorations.map(tr.mapping, tr.doc)
              : decorations
          },
        },
        props: {
          decorations(state) {
            return this.getState(state)
          },
          handleClick(view, pos) {
            // The innermost thread when comments overlap.
            const [found] = this.getState(view.state)
              .find(pos, pos, (spec) => spec.threadId !== undefined)
              .sort((a, b) => a.to - a.from - (b.to - b.from))
            if (found) onOpen(found.spec.threadId)
            // The caret still moves there, to keep editing.
            return false
          },
        },
      }),
    ]
  },
})
