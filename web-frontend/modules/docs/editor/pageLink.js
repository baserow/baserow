import { Node, mergeAttributes } from '@tiptap/core'
import { Suggestion } from '@tiptap/suggestion'
import { PluginKey } from '@tiptap/pm/state'
import { VueNodeViewRenderer, VueRenderer } from '@tiptap/vue-3'
import tippy from 'tippy.js'

import DocsPageLink from '@baserow/modules/docs/components/DocsPageLink'
import DocsPagePicker from '@baserow/modules/docs/components/DocsPagePicker'

// Typing this opens the page picker, like in Notion.
export const PAGE_LINK_TRIGGER = '[['

/**
 * The visible pages of a docs application in sidebar order, read from the
 * store so titles, new and deleted pages show up right away.
 */
export const getDocsPages = (store, docsId) =>
  [...(store.getters['application/get'](docsId)?.pages ?? [])].sort(
    (a, b) => a.order - b.order || a.id - b.id
  )

/**
 * @return The page a link points at, or undefined when it's deleted or trashed.
 */
export const findLinkedPage = (pages, pageId) =>
  pageId == null ? undefined : pages.find((p) => p.id === Number(pageId))

/**
 * @return What a link to the page shows: its title, or that it was deleted.
 */
export function pageTitle(i18n, page) {
  if (!page) return i18n.t('docsPageLink.deleted')
  return page.title || i18n.t('docsPageEditor.untitled')
}

const render = () => {
  let popup
  let component
  return {
    onStart: (props) => {
      component = new VueRenderer(DocsPagePicker, {
        editor: props.editor,
        props,
      })
      if (!props.clientRect) return
      popup = tippy('body', {
        getReferenceClientRect: props.clientRect,
        appendTo: () => document.body,
        content: component.element,
        showOnCreate: true,
        interactive: true,
        trigger: 'manual',
        placement: 'bottom-start',
        offset: [0, 5],
      })
    },
    onUpdate: (props) => {
      component.updateProps(props)
      if (props.clientRect) {
        popup?.[0].setProps({ getReferenceClientRect: props.clientRect })
      }
    },
    onKeyDown: (props) => {
      if (props.event.key === 'Escape') {
        popup?.[0].hide()
        return true
      }
      return component.ref?.onKeyDown(props)
    },
    onExit: () => {
      popup?.[0].destroy()
      component?.destroy()
    },
  }
}

/**
 * A link to another page of the same docs. It stores only the page id, so the
 * chip always shows the page's current title, or that it was deleted. Typing
 * `[[` opens a picker of the pages to link to.
 */
export const PageLinkNode = Node.create({
  name: 'pageLink',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,

  addOptions() {
    return {
      // Returns the pages that can be linked, see `getDocsPages`.
      getPages: () => [],
      i18n: null,
    }
  },

  addAttributes() {
    return { pageId: { default: null } }
  },

  parseHTML() {
    return [
      {
        tag: 'a[data-docs-page-link]',
        getAttrs: (dom) => ({
          pageId: Number(dom.getAttribute('data-page-id')) || null,
        }),
      },
    ]
  },

  renderHTML({ node, HTMLAttributes }) {
    const page = findLinkedPage(this.options.getPages(), node.attrs.pageId)
    return [
      'a',
      mergeAttributes(HTMLAttributes, {
        'data-docs-page-link': '',
        'data-page-id': node.attrs.pageId,
      }),
      pageTitle(this.options.i18n, page),
    ]
  },

  renderText({ node }) {
    return pageTitle(
      this.options.i18n,
      findLinkedPage(this.options.getPages(), node.attrs.pageId)
    )
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsPageLink)
  },

  addProseMirrorPlugins() {
    const pagesMatching = (query) =>
      this.options
        .getPages()
        .filter((page) =>
          pageTitle(this.options.i18n, page)
            .toLowerCase()
            .includes(query.toLowerCase())
        )
    return [
      Suggestion({
        editor: this.editor,
        char: PAGE_LINK_TRIGGER,
        pluginKey: new PluginKey('docsPageLink'),
        allowSpaces: true,
        // Closes once nothing matches, so typing on after `[[` is text.
        allow: ({ state, range }) =>
          pagesMatching(
            state.doc.textBetween(
              range.from + PAGE_LINK_TRIGGER.length,
              range.to
            )
          ).length > 0,
        items: ({ query }) =>
          pagesMatching(query).map((page) => ({
            id: page.id,
            name: pageTitle(this.options.i18n, page),
          })),
        command: ({ editor, range, props }) =>
          editor
            .chain()
            .focus()
            .deleteRange(range)
            .insertContent([
              { type: 'pageLink', attrs: { pageId: props.id } },
              { type: 'text', text: ' ' },
            ])
            .run(),
        render,
      }),
    ]
  },
})
