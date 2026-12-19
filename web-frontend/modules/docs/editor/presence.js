import { Extension } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import {
  absolutePositionToRelativePosition,
  relativePositionToAbsolutePosition,
  ySyncPluginKey,
} from '@tiptap/y-tiptap'
import * as Y from 'yjs'

export const docsPresencePluginKey = new PluginKey('docsPresence')

function encodePosition(relativePosition) {
  const bytes = Y.encodeRelativePosition(relativePosition)
  return btoa(String.fromCharCode(...bytes))
}

function decodePosition(encoded) {
  try {
    return Y.decodeRelativePosition(
      Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0))
    )
  } catch {
    return null
  }
}

// The collaboration state, when it can map between editor and Yjs positions.
function getSyncState(state) {
  const ystate = ySyncPluginKey.getState(state)
  const binding = ystate?.binding
  if (
    !binding ||
    binding.invalidContentError !== null ||
    ystate.snapshot != null ||
    ystate.prevSnapshot != null ||
    binding.mapping.size === 0
  ) {
    return null
  }
  return ystate
}

/**
 * The selection of the editor as encoded Yjs relative positions, which keep
 * pointing at the same text while others edit before it. Null while the text
 * isn't focused, so opening a page doesn't show a cursor at its start.
 */
export function getPresenceSelection(view) {
  const ystate = view && !view.isDestroyed && getSyncState(view.state)
  if (!ystate || !view.hasFocus()) return null
  const { anchor, head } = view.state.selection
  const { type, mapping } = ystate.binding
  return {
    anchor: encodePosition(
      absolutePositionToRelativePosition(anchor, type, mapping)
    ),
    head: encodePosition(
      absolutePositionToRelativePosition(head, type, mapping)
    ),
  }
}

function createCaret({ name, color }) {
  const caret = document.createElement('span')
  caret.className = 'docs-remote-caret'
  caret.style.borderColor = color
  const label = document.createElement('span')
  label.className = 'docs-remote-caret__label'
  label.style.backgroundColor = color
  // The name is drawn by CSS from this attribute: text in the caret would
  // take the browser's cursor when clicking past the end of a line, and what's
  // typed then would be lost.
  label.dataset.name = name
  caret.append(label)
  return caret
}

function createDecorations(state, remotes) {
  const ystate = getSyncState(state)
  if (!ystate) return DecorationSet.empty
  const { doc, type, binding } = ystate
  const max = Math.max(state.doc.content.size - 1, 0)
  const toAbsolute = (encoded) => {
    const relative = encoded && decodePosition(encoded)
    const pos =
      relative &&
      relativePositionToAbsolutePosition(doc, type, relative, binding.mapping)
    return typeof pos === 'number' ? Math.min(pos, max) : null
  }
  const decorations = []
  for (const remote of remotes) {
    const anchor = toAbsolute(remote.anchor)
    const head = toAbsolute(remote.head)
    if (anchor === null || head === null) continue
    decorations.push(
      Decoration.widget(head, () => createCaret(remote), {
        key: `${remote.presenceId}:${remote.name}:${remote.color}`,
        side: 10,
      })
    )
    if (anchor !== head) {
      decorations.push(
        Decoration.inline(
          Math.min(anchor, head),
          Math.max(anchor, head),
          {
            class: 'docs-remote-selection',
            // Its colour, a quarter opaque.
            style: `background-color: ${remote.color}40`,
          },
          { inclusiveStart: false, inclusiveEnd: true }
        )
      )
    }
  }
  return DecorationSet.create(state.doc, decorations)
}

/**
 * Shows where the others on the page are: a caret with their name, and their
 * selection. `getRemotes` returns `{ presenceId, name, color, anchor, head }`
 * for each, with `anchor` and `head` as `getPresenceSelection` makes them.
 * Dispatch a transaction with this plugin's meta when they change.
 * `onSelectionChange` is called when the local selection or focus changes.
 */
export const DocsPresence = Extension.create({
  name: 'docsPresence',

  addOptions() {
    return { getRemotes: () => [], onSelectionChange: () => {} }
  },

  addProseMirrorPlugins() {
    const { getRemotes, onSelectionChange } = this.options
    return [
      new Plugin({
        key: docsPresencePluginKey,
        state: {
          init: () => DecorationSet.empty,
          apply(tr, decorations, oldState, newState) {
            // Remote edits change the Yjs positions the carets point at.
            if (
              tr.getMeta(docsPresencePluginKey) ||
              ySyncPluginKey.getState(newState)?.isChangeOrigin
            ) {
              return createDecorations(newState, getRemotes())
            }
            return tr.docChanged
              ? decorations.map(tr.mapping, tr.doc)
              : decorations
          },
        },
        props: {
          decorations: (state) => docsPresencePluginKey.getState(state),
          handleDOMEvents: {
            focus: () => onSelectionChange(),
            blur: () => onSelectionChange(),
          },
        },
        view: () => ({
          update(view, prevState) {
            if (
              view.state.doc !== prevState.doc ||
              !view.state.selection.eq(prevState.selection)
            ) {
              onSelectionChange()
            }
          },
        }),
      }),
    ]
  },
})
