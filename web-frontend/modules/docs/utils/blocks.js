import { onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * Whether the page can be edited, for the component of a block. `isEditable`
 * isn't reactive, but `setEditable` emits `update`, so it follows from there.
 *
 * @param {import('@tiptap/core').Editor} editor The page's editor.
 * @return {import('vue').Ref<boolean>}
 */
export function useEditable(editor) {
  const editable = ref(editor.isEditable)
  const sync = () => {
    editable.value = editor.isEditable
  }
  onMounted(() => {
    sync()
    editor.on('update', sync)
  })
  onBeforeUnmount(() => editor.off('update', sync))
  return editable
}

/**
 * A menu under a button of a block, usable with the keyboard. The menu is
 * rendered at the end of the page, so tabbing from the button would not reach
 * it: opening moves the focus into it, and closing gives it back.
 *
 * `opener`, `context` and `list` are the template refs of the button, its
 * `Context` and the `MenuList` in it.
 */
export function useBlockMenu() {
  const opener = ref(null)
  const context = ref(null)
  const list = ref(null)
  const isOpen = ref(false)

  async function toggle() {
    if (context.value.isOpen()) {
      context.value.hide()
      return
    }
    // The list only renders once the menu has been opened.
    await context.value.show(opener.value.$el, 'bottom', 'left', 4)
    list.value?.reset()
    list.value?.focus()
  }

  function close() {
    context.value.hide()
    opener.value?.$el.focus()
  }

  // Tabbing out of either end closes the menu and continues from its button,
  // as if the menu came right after the button on the page.
  function onTab(event) {
    const focusable = [
      ...event.currentTarget.querySelectorAll('input, button:not([disabled])'),
    ]
    const edge = event.shiftKey ? focusable[0] : focusable.at(-1)
    if (document.activeElement === edge) close()
  }

  return { opener, context, list, isOpen, toggle, close, onTab }
}
