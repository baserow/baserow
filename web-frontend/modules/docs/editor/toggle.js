import { Node, mergeAttributes } from '@tiptap/core'
import { VueNodeViewRenderer } from '@tiptap/vue-3'
import { Fragment } from '@tiptap/pm/model'
import { TextSelection } from '@tiptap/pm/state'

import DocsToggle from '@baserow/modules/docs/components/DocsToggle'

/**
 * The first line of a toggle, always shown.
 */
export const ToggleSummary = Node.create({
  name: 'toggleSummary',
  content: 'inline*',
  defining: true,
  selectable: false,

  parseHTML() {
    return [{ tag: 'div[data-docs-toggle-summary]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, {
        'data-docs-toggle-summary': '',
        class: 'docs-toggle__summary',
      }),
      0,
    ]
  },
})

/**
 * The blocks a toggle shows when it's open.
 */
export const ToggleContent = Node.create({
  name: 'toggleContent',
  content: 'block+',
  defining: true,
  selectable: false,

  parseHTML() {
    return [{ tag: 'div[data-docs-toggle-content]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, {
        'data-docs-toggle-content': '',
        class: 'docs-toggle__content',
      }),
      0,
    ]
  },
})

/**
 * A line that opens to show the blocks under it, like Notion's toggle. Whether
 * it's open is up to each reader and never stored, so opening one doesn't open
 * it for everyone else; the node view keeps it.
 */
export const Toggle = Node.create({
  name: 'toggle',
  group: 'block',
  content: 'toggleSummary toggleContent',
  defining: true,

  parseHTML() {
    return [{ tag: 'div[data-docs-toggle]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, { 'data-docs-toggle': '' }),
      0,
    ]
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsToggle, {
      stopEvent: ({ event }) =>
        !!event.target.closest?.('.docs-toggle__button'),
    })
  },

  addKeyboardShortcuts() {
    const inSummary = (state) => {
      const { $from, empty } = state.selection
      return empty && $from.parent.type.name === 'toggleSummary'
    }
    return {
      // Moves the text after the cursor to a new first line inside the toggle,
      // which opens it, like Notion.
      Enter: ({ editor }) => {
        const { state, view } = editor
        if (!inSummary(state)) return false
        const { $from } = state.selection
        const paragraph = state.schema.nodes.paragraph
        const rest = $from.parent.content.cut($from.parentOffset)
        const contentStart = $from.after()
        const tr = state.tr.delete($from.pos, $from.end())
        const at = tr.mapping.map(contentStart) + 1
        const first = tr.doc.nodeAt(at)
        const line = paragraph.create(null, rest)
        // An empty first line takes the text, so no empty line stays below.
        if (first?.type === paragraph && !first.content.size) {
          tr.replaceWith(at, at + first.nodeSize, line)
        } else {
          tr.insert(at, line)
        }
        tr.setSelection(TextSelection.create(tr.doc, at + 1))
        view.dispatch(tr.scrollIntoView())
        return true
      },
      // At the start of the line, turns the toggle back into plain blocks.
      Backspace: ({ editor }) => {
        const { state, view } = editor
        if (!inSummary(state) || state.selection.$from.parentOffset > 0) {
          return false
        }
        const { $from } = state.selection
        const togglePos = $from.before($from.depth - 1)
        const toggle = state.doc.nodeAt(togglePos)
        const content = toggle.lastChild
        // An empty toggle leaves only its line.
        const isEmpty =
          content.childCount === 1 &&
          content.firstChild.isTextblock &&
          !content.firstChild.content.size
        const blocks = Fragment.from(
          state.schema.nodes.paragraph.create(null, $from.parent.content)
        ).append(isEmpty ? Fragment.empty : content.content)
        const $toggle = state.doc.resolve(togglePos)
        const index = $toggle.index()
        if (!$toggle.parent.canReplace(index, index + 1, blocks)) return false
        const tr = state.tr.replaceWith(
          togglePos,
          togglePos + toggle.nodeSize,
          blocks
        )
        tr.setSelection(TextSelection.create(tr.doc, togglePos + 1))
        view.dispatch(tr.scrollIntoView())
        return true
      },
    }
  },
})
