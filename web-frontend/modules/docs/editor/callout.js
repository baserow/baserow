import { Node, mergeAttributes } from '@tiptap/core'
import { VueNodeViewRenderer } from '@tiptap/vue-3'

import DocsCallout from '@baserow/modules/docs/components/DocsCallout'

export const DEFAULT_CALLOUT_ICON = '💡'
export const DEFAULT_CALLOUT_COLOR = 'gray'

/**
 * A coloured box with an emoji, holding blocks, like Notion's callout. Stores
 * `icon` (the emoji) and `color` (a `DOCS_COLORS` name).
 */
export const Callout = Node.create({
  name: 'callout',
  group: 'block',
  content: 'block+',
  defining: true,

  addAttributes() {
    return {
      icon: {
        default: DEFAULT_CALLOUT_ICON,
        parseHTML: (element) => element.getAttribute('data-icon'),
        renderHTML: ({ icon }) => ({ 'data-icon': icon }),
      },
      color: {
        default: DEFAULT_CALLOUT_COLOR,
        parseHTML: (element) => element.getAttribute('data-color'),
        renderHTML: ({ color }) => ({ 'data-color': color }),
      },
    }
  },

  parseHTML() {
    return [{ tag: 'div[data-docs-callout]' }]
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'div',
      mergeAttributes(HTMLAttributes, { 'data-docs-callout': '' }),
      0,
    ]
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsCallout, {
      // Clicks in the icon menu stay with its buttons.
      stopEvent: ({ event }) =>
        !!event.target.closest?.('.docs-callout__aside'),
    })
  },
})
