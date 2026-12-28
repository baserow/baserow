import { Node, mergeAttributes } from '@tiptap/core'
import { VueNodeViewRenderer } from '@tiptap/vue-3'

import DocsDatabaseView from '@baserow/modules/docs/components/DocsDatabaseView'

// An attribute holding a list, which HTML, used when copying and pasting the
// block, keeps as JSON.
function jsonAttribute(name, fallback) {
  return {
    default: fallback,
    parseHTML: (element) => {
      try {
        const value = JSON.parse(element.getAttribute(`data-${name}`))
        return Array.isArray(value) ? value : fallback
      } catch {
        return fallback
      }
    },
    renderHTML: (attributes) => ({
      [`data-${name}`]: JSON.stringify(attributes[name] ?? fallback),
    }),
  }
}

/**
 * A block that shows the rows of a Baserow grid view inside the page. It only
 * stores which view to show and its own filters and sorts; rows are always
 * read live with the reader's own permissions, so nobody sees rows they could
 * not open in the database.
 */
export const DatabaseView = Node.create({
  name: 'databaseView',
  group: 'block',
  atom: true,
  draggable: true,

  addOptions() {
    return { workspaceId: null }
  },

  addAttributes() {
    return {
      databaseId: { default: null },
      tableId: { default: null },
      viewId: { default: null },
      // The block's own filters and sorts, applied on top of the view's, so
      // each block can show another slice of the view without changing it.
      // Filters are `{ id, field, type, value }`, sorts `{ field, order, type }`.
      filters: jsonAttribute('filters', []),
      filterType: { default: 'AND' },
      sorts: jsonAttribute('sorts', []),
    }
  },

  parseHTML() {
    return [{ tag: 'div[data-docs-database-view]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, { 'data-docs-database-view': '' }),
    ]
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsDatabaseView, {
      // The editor leaves clicks and keys in the rows to the cells, so it does
      // not select and scroll to the whole block when someone edits a cell.
      // The same goes for the block's buttons and links, so Enter and Space
      // press them instead of editing the page. The rest of the header still
      // selects the block, to move or delete it.
      stopEvent: ({ event }) =>
        !!event.target.closest?.(
          '.docs-database-view__scroll, .docs-database-view .button'
        ),
    })
  },
})
