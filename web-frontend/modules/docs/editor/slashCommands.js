import { Extension } from '@tiptap/core'
import { Suggestion } from '@tiptap/suggestion'
import { PluginKey } from '@tiptap/pm/state'
import { VueRenderer } from '@tiptap/vue-3'
import tippy from 'tippy.js'

import DocsSlashMenu from '@baserow/modules/docs/components/DocsSlashMenu'
import { PAGE_LINK_TRIGGER } from '@baserow/modules/docs/editor/pageLink'
import { turnInto } from '@baserow/modules/docs/editor/blockActions'

const EMPTY_TOGGLE = {
  type: 'toggle',
  content: [
    { type: 'toggleSummary' },
    { type: 'toggleContent', content: [{ type: 'paragraph' }] },
  ],
}

/**
 * The blocks the `/` menu inserts, in the order it lists them. `run` receives a
 * chain that already removed the typed `/query`.
 */
export const getSlashCommands = (i18n) => [
  {
    name: i18n.t('docsSlashMenu.text'),
    icon: 'baserow-icon-paragraph',
    run: (chain) => chain.setParagraph().run(),
  },
  {
    name: i18n.t('docsSlashMenu.heading1'),
    icon: 'baserow-icon-heading-1',
    run: (chain) => chain.setHeading({ level: 1 }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.heading2'),
    icon: 'baserow-icon-heading-2',
    run: (chain) => chain.setHeading({ level: 2 }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.heading3'),
    icon: 'baserow-icon-heading-3',
    run: (chain) => chain.setHeading({ level: 3 }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.bulletList'),
    icon: 'iconoir-list',
    run: (chain) => chain.toggleBulletList().run(),
  },
  {
    name: i18n.t('docsSlashMenu.orderedList'),
    icon: 'baserow-icon-ordered-list',
    run: (chain) => chain.toggleOrderedList().run(),
  },
  {
    name: i18n.t('docsSlashMenu.taskList'),
    icon: 'iconoir-task-list',
    run: (chain) => chain.toggleTaskList().run(),
  },
  {
    name: i18n.t('docsSlashMenu.table'),
    icon: 'iconoir-table',
    run: (chain) =>
      chain.insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.databaseView'),
    icon: 'iconoir-database',
    run: (chain) => chain.insertContent({ type: 'databaseView' }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.dashboardView'),
    icon: 'iconoir-dashboard-speed',
    run: (chain) => chain.insertContent({ type: 'dashboardView' }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.image'),
    icon: 'iconoir-media-image',
    run: (chain) => chain.insertContent({ type: 'docsImage' }).run(),
  },
  {
    name: i18n.t('docsSlashMenu.pageLink'),
    icon: 'iconoir-page',
    // Opens the page picker, as typing it does.
    run: (chain) => chain.insertContent(PAGE_LINK_TRIGGER).run(),
  },
  {
    name: i18n.t('docsSlashMenu.quote'),
    icon: 'iconoir-quote',
    run: (chain) => chain.toggleBlockquote().run(),
  },
  {
    name: i18n.t('docsSlashMenu.callout'),
    icon: 'iconoir-light-bulb',
    run: (chain) => chain.wrapIn('callout').run(),
  },
  {
    name: i18n.t('docsSlashMenu.toggle'),
    icon: 'iconoir-nav-arrow-right',
    // The line typed so far becomes the toggle's line.
    run: (chain) =>
      chain
        .command(({ state, commands }) => {
          const { $from } = state.selection
          return (
            ($from.depth > 0 && !!turnInto(state, $from.before(), 'toggle')) ||
            commands.insertContent(EMPTY_TOGGLE)
          )
        })
        .run(),
  },
  {
    name: i18n.t('docsSlashMenu.code'),
    icon: 'iconoir-code',
    run: (chain) => chain.toggleCodeBlock().run(),
  },
  {
    name: i18n.t('docsSlashMenu.divider'),
    icon: 'iconoir-minus',
    run: (chain) => chain.setHorizontalRule().run(),
  },
]

const filterCommands = (i18n, query) =>
  getSlashCommands(i18n).filter((item) =>
    item.name.toLowerCase().includes(query.toLowerCase())
  )

const render = () => {
  let popup
  let component
  return {
    onStart: (props) => {
      component = new VueRenderer(DocsSlashMenu, {
        editor: props.editor,
        props,
      })
      if (!props.clientRect) {
        return
      }
      popup = tippy('body', {
        getReferenceClientRect: props.clientRect,
        appendTo: () => document.body,
        content: component.element,
        showOnCreate: true,
        interactive: true,
        trigger: 'manual',
        // Placed like the mention list (core `editor/suggestion.js`).
        placement: 'top-start',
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
 * Typing `/` opens a menu of blocks to insert, like in Notion.
 */
export const createSlashCommands = (i18n) =>
  Extension.create({
    name: 'docsSlashCommands',
    addProseMirrorPlugins() {
      return [
        Suggestion({
          editor: this.editor,
          char: '/',
          pluginKey: new PluginKey('docsSlashCommands'),
          // Block names have spaces, like "Heading 1".
          allowSpaces: true,
          // Not inside tables: their own controls handle rows and columns.
          // Closes once nothing matches, so typing on after a `/` is text.
          allow: ({ editor, state, range }) =>
            !editor.isActive('table') &&
            filterCommands(
              i18n,
              state.doc.textBetween(range.from + 1, range.to)
            ).length > 0,
          items: ({ query }) => filterCommands(i18n, query),
          command: ({ editor, range, props }) =>
            props.run(editor.chain().focus().deleteRange(range)),
          render,
        }),
      ]
    },
  })
