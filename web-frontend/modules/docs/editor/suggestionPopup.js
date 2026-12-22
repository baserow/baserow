import { exitSuggestion } from '@tiptap/suggestion'
import { VueRenderer } from '@tiptap/vue-3'
import tippy from 'tippy.js'

import DocsSlashMenu from '@baserow/modules/docs/components/DocsSlashMenu'

/**
 * The `render` option of a suggestion that lists its items in a popup at the
 * cursor, placed like the mention list (core `editor/suggestion.js`).
 *
 * @param {import('@tiptap/pm/state').PluginKey} pluginKey The suggestion's key.
 * @param {object} menuProps Extra props for `DocsSlashMenu`.
 */
export const createSuggestionPopup =
  (pluginKey, menuProps = {}) =>
  () => {
    let popup
    let component
    return {
      onStart: (props) => {
        component = new VueRenderer(DocsSlashMenu, {
          editor: props.editor,
          props: { ...props, ...menuProps },
        })
        if (!props.clientRect) return
        popup = tippy('body', {
          getReferenceClientRect: props.clientRect,
          appendTo: () => document.body,
          content: component.element,
          showOnCreate: true,
          interactive: true,
          trigger: 'manual',
          placement: 'top-start',
          offset: [0, 5],
          // Ends the suggestion, which removes the popup. Only hiding it would
          // leave Enter inserting the selected item of a menu nobody sees.
          hideOnClick: false,
          // Everything is inside the body, so no click would be outside of it.
          triggerTarget: document.createElement('div'),
          onClickOutside: (_, event) => {
            // Ending it redraws the typed text, and a click there would then
            // put the cursor in the wrong place.
            if (!event.target.closest?.('.suggestion')) {
              exitSuggestion(props.editor.view, pluginKey)
            }
          },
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
