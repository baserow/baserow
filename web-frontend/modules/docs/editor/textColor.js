import { Mark, mergeAttributes } from '@tiptap/core'

import { isDocsColor } from '@baserow/modules/docs/editor/colors'

/**
 * A mark that stores one of the `DOCS_COLORS` names in `color`, rendered as a
 * span with a BEM modifier class, such as `docs-text-color--red`.
 */
const createColorMark = (name, block, attribute) =>
  Mark.create({
    name,

    addAttributes() {
      return {
        color: {
          default: null,
          parseHTML: (element) => element.getAttribute(attribute),
          renderHTML: ({ color }) => ({
            [attribute]: color,
            class: `${block} ${block}--${color}`,
          }),
        },
      }
    },

    parseHTML() {
      return [
        {
          tag: `span[${attribute}]`,
          getAttrs: (element) =>
            isDocsColor(element.getAttribute(attribute)) ? null : false,
        },
      ]
    },

    renderHTML({ HTMLAttributes }) {
      return ['span', mergeAttributes(HTMLAttributes), 0]
    },
  })

/** The colour of the text itself. */
export const TextColor = createColorMark(
  'textColor',
  'docs-text-color',
  'data-text-color'
)

/** A coloured background behind the text, like a highlighter. */
export const TextBackground = createColorMark(
  'textBackground',
  'docs-text-background',
  'data-text-background'
)
