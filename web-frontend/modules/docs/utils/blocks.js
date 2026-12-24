import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NodeSelection, TextSelection } from '@tiptap/pm/state'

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
 * @return {boolean} Whether nothing has the focus, like after the focused element
 *   was removed.
 */
export function hasLostFocus() {
  return !document.activeElement || document.activeElement === document.body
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

/**
 * Focuses the page with the cursor on the line after a block, for when the focused
 * element in the block is gone. The block itself is selected after inserting it, so
 * typing would replace it. Without an empty line after it one is added, so typing
 * doesn't change the next block or leave the callout or cell the block is in.
 *
 * @param {import('@tiptap/core').Editor} editor The page's editor.
 * @param {number} pos Where the block starts.
 */
export function focusAfterBlock(editor, pos) {
  editor
    .chain()
    .command(({ tr }) => {
      const after = pos + tr.doc.nodeAt(pos).nodeSize
      const next = tr.doc.resolve(after).nodeAfter
      if (!next?.isTextblock || next.content.size) {
        tr.insert(after, editor.schema.nodes.paragraph.create())
      }
      tr.setSelection(TextSelection.create(tr.doc, after + 1))
      return true
    })
    .focus(null, { scrollIntoView: false })
    .run()
}

/**
 * The same for blocks that were just inserted, which leaves the last one selected,
 * or the cursor after it when they split a line.
 *
 * @param {import('@tiptap/core').Editor} editor The page's editor.
 */
export function focusAfterInserted(editor) {
  const { selection } = editor.state
  if (selection instanceof NodeSelection) {
    focusAfterBlock(editor, selection.from)
  } else {
    editor.commands.focus(null, { scrollIntoView: false })
  }
}

/**
 * Keeps an open menu, which starts next to its button, inside
 * the visible part of the page: on the other side of the button when there's
 * more room, moved sideways, and scrolling when it's still too high.
 *
 * @param {import('vue').Ref} menu The template ref of the menu, rendered while
 *   it's open.
 * @param {import('vue').Ref} button The template ref of its button.
 * @param {Function} content Returns what the size of the menu depends on.
 */
export function useMenuInView(menu, button, content = () => null) {
  watch(
    [menu, content],
    () => {
      if (menu.value) keepInView(menu.value, button.value)
    },
    { flush: 'post' }
  )
}

const VIEW_MARGIN = 8

function keepInView(menu, button) {
  menu.style.translate = ''
  menu.style.maxHeight = ''
  const page = menu.closest('.docs-page')
  const { top: pageTop, left: pageLeft } = page.getBoundingClientRect()
  // The client size leaves out the page's scrollbars.
  const view = {
    top: Math.max(pageTop, 0) + VIEW_MARGIN,
    bottom:
      Math.min(pageTop + page.clientHeight, window.innerHeight) - VIEW_MARGIN,
    left: Math.max(pageLeft, 0) + VIEW_MARGIN,
    right:
      Math.min(pageLeft + page.clientWidth, window.innerWidth) - VIEW_MARGIN,
  }
  const anchor = button.getBoundingClientRect()
  const placed = menu.getBoundingClientRect()
  // By their centers, as some menus start next to their button.
  const placedAbove = placed.top + placed.bottom < anchor.top + anchor.bottom
  const gap = placedAbove
    ? anchor.top - placed.bottom
    : placed.top - anchor.bottom
  const roomAbove = anchor.top - gap - view.top
  const roomBelow = view.bottom - anchor.bottom - gap
  const room = placedAbove ? roomAbove : roomBelow
  const otherRoom = placedAbove ? roomBelow : roomAbove
  const flip = placed.height > room && otherRoom > room
  const above = placedAbove !== flip
  const height = Math.min(placed.height, flip ? otherRoom : room)
  if (height < placed.height) menu.style.maxHeight = `${height}px`

  // Measured again, as a lower menu above its button starts further down.
  const { top, left, width } = menu.getBoundingClientRect()
  const newTop = above ? anchor.top - gap - height : anchor.bottom + gap
  const newLeft = Math.max(Math.min(left, view.right - width), view.left)
  menu.style.translate = `${newLeft - left}px ${newTop - top}px`
}
