<template>
  <BubbleMenu
    class="docs-table-menu"
    :editor="editor"
    plugin-key="docsTableMenu"
    :should-show="({ editor: e }) => e.isEditable && e.isActive('table')"
    :options="{ placement: 'top-end', offset: 6, strategy: 'absolute' }"
    :get-referenced-virtual-element="getTableElement"
    :update-delay="0"
  >
    <button
      ref="handle"
      v-tooltip="$t('docsTableMenu.options')"
      type="button"
      class="docs-table-menu__handle"
      :class="{ 'docs-table-menu__handle--open': open }"
      :aria-label="$t('docsTableMenu.options')"
      aria-haspopup="menu"
      :aria-expanded="open"
      @mousedown.prevent
      @click="toggle"
    >
      <i class="iconoir-more-horiz" aria-hidden="true"></i>
    </button>
    <div
      v-if="open"
      ref="list"
      role="menu"
      class="docs-slash-menu docs-table-menu__list"
      :aria-label="$t('docsTableMenu.options')"
      @keydown="onMenuKeyDown"
    >
      <button
        v-for="action in actions"
        :key="action.key"
        type="button"
        role="menuitem"
        class="docs-slash-menu__item"
        :class="{ 'docs-table-menu__item--danger': action.danger }"
        @mousedown.prevent
        @click="run(action)"
      >
        <i
          class="docs-slash-menu__icon"
          :class="action.icon"
          aria-hidden="true"
        ></i>
        {{ action.label }}
      </button>
    </div>
  </BubbleMenu>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useNuxtApp } from '#imports'
import { BubbleMenu } from '@tiptap/vue-3/menus'

import {
  getTableActions,
  onMenuKeyDown,
  runTableAction,
} from '@baserow/modules/docs/editor/tableActions'

const props = defineProps({
  editor: { type: Object, required: true },
})

const { $i18n } = useNuxtApp()
const open = ref(false)
const handle = ref(null)
const list = ref(null)

const actions = computed(() => getTableActions($i18n, 'table'))

// Moving the cursor closes the open menu, so it never shows for another table.
const close = () => (open.value = false)

// Opened with the keyboard (a click without pointer), focus goes to the first
// item so the arrow keys work.
async function toggle(event) {
  open.value = !open.value
  if (open.value && event.detail === 0) {
    await nextTick()
    list.value?.querySelector('button')?.focus()
  }
}

function run(action) {
  runTableAction(props.editor, action)
  open.value = false
}

// Escape closes the menu and returns to the editor.
function onKeyDown(event) {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    open.value = false
    props.editor.commands.focus()
  }
}

onMounted(() => {
  props.editor.on('selectionUpdate', close)
  // Capturing runs before the editor's own Tab handling.
  document.addEventListener('keydown', onKeyDown, true)
})
onBeforeUnmount(() => {
  props.editor.off('selectionUpdate', close)
  document.removeEventListener('keydown', onKeyDown, true)
})

// Anchors the menu to the table the cursor is in, not to the cursor, so it
// stays put while typing in cells.
function getTableElement() {
  return {
    getBoundingClientRect: () => {
      const { view, state, isDestroyed } = props.editor
      if (isDestroyed) {
        return new DOMRect()
      }
      const { node } = view.domAtPos(state.selection.from)
      const element = node.nodeType === 1 ? node : node.parentElement
      const table = element?.closest('table')
      return table ? table.getBoundingClientRect() : new DOMRect()
    },
  }
}
</script>
