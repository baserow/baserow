import { Node, mergeAttributes } from '@tiptap/core'
import { VueNodeViewRenderer } from '@tiptap/vue-3'

import DocsDashboardView from '@baserow/modules/docs/components/DocsDashboardView'

/**
 * A block that shows the widgets of a Baserow dashboard inside the page. It
 * only stores which dashboard to show; the widgets and their data are always
 * read live with the reader's own permissions.
 */
export const DashboardView = Node.create({
  name: 'dashboardView',
  group: 'block',
  atom: true,
  draggable: true,

  addOptions() {
    return { workspaceId: null }
  },

  addAttributes() {
    return { dashboardId: { default: null } }
  },

  parseHTML() {
    return [{ tag: 'div[data-docs-dashboard-view]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, { 'data-docs-dashboard-view': '' }),
    ]
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsDashboardView, {
      // Clicks and keys in the widgets and buttons belong to them, so the
      // editor doesn't select the whole block instead.
      stopEvent: ({ event }) =>
        !!event.target.closest?.(
          '.docs-dashboard-view__board, .docs-dashboard-view .button'
        ),
    })
  },
})
