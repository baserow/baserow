import { TaskItem } from '@tiptap/extension-task-item'

/**
 * The to-do of a page. It can hold sub-tasks, so Tab indents it like a bullet,
 * and ticking it from the keyboard keeps the focus on its checkbox.
 */
export const DocsTaskItem = TaskItem.extend({
  addNodeView() {
    const createView = this.parent()
    return (props) => {
      const view = createView(props)
      const { editor, getPos } = props
      const checkbox = view.dom.querySelector('input[type="checkbox"]')
      // TaskItem moves the focus into the text on every change, so the next
      // Space would be typed there. A mouse click never focuses the checkbox,
      // so only the keyboard gets here. Captured, to run before TaskItem.
      view.dom.addEventListener(
        'change',
        (event) => {
          if (
            event.target !== checkbox ||
            document.activeElement !== checkbox ||
            !editor.isEditable
          ) {
            return
          }
          event.stopPropagation()
          const pos = getPos()
          if (typeof pos !== 'number') return
          editor.view.dispatch(
            editor.state.tr.setNodeAttribute(pos, 'checked', checkbox.checked)
          )
        },
        true
      )
      return view
    }
  },
}).configure({ nested: true })
