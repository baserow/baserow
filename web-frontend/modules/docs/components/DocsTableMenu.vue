<template>
  <BubbleMenu
    :editor="editor"
    plugin-key="docsTableMenu"
    :should-show="({ editor: e }) => e.isEditable && e.isActive('table')"
    :options="{ placement: 'top-end', offset: 6, strategy: 'fixed' }"
    :get-referenced-virtual-element="getTableElement"
    :update-delay="0"
  >
    <div class="docs-table-menu">
      <button
        v-tooltip="$t('docsTableMenu.options')"
        class="docs-table-menu__handle"
        :class="{ 'docs-table-menu__handle--open': open }"
        @mousedown.prevent
        @click="open = !open"
      >
        <i class="iconoir-more-horiz"></i>
      </button>
      <ul v-if="open" class="docs-slash-menu docs-table-menu__list">
        <li
          v-for="action in actions"
          :key="action.label"
          class="docs-slash-menu__item"
          :class="{ 'docs-table-menu__item--danger': action.danger }"
          @mousedown.prevent
          @click="run(action)"
        >
          <i class="docs-slash-menu__icon" :class="action.icon"></i>
          {{ action.label }}
        </li>
      </ul>
    </div>
  </BubbleMenu>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useNuxtApp } from '#imports'
import { BubbleMenu } from '@tiptap/vue-3/menus'

const props = defineProps({
  editor: { type: Object, required: true },
})

const { $i18n } = useNuxtApp()
const open = ref(false)

const actions = computed(() => [
  {
    label: $i18n.t('docsTableMenu.addRowBelow'),
    icon: 'iconoir-arrow-down',
    run: (chain) => chain.addRowAfter(),
  },
  {
    label: $i18n.t('docsTableMenu.addColumnRight'),
    icon: 'iconoir-arrow-right',
    run: (chain) => chain.addColumnAfter(),
  },
  {
    label: $i18n.t('docsTableMenu.toggleHeaderRow'),
    icon: 'iconoir-table-rows',
    run: (chain) => chain.toggleHeaderRow(),
  },
  {
    label: $i18n.t('docsTableMenu.deleteRow'),
    icon: 'iconoir-minus',
    run: (chain) => chain.deleteRow(),
  },
  {
    label: $i18n.t('docsTableMenu.deleteColumn'),
    icon: 'iconoir-minus',
    run: (chain) => chain.deleteColumn(),
  },
  {
    label: $i18n.t('docsTableMenu.deleteTable'),
    icon: 'iconoir-bin',
    danger: true,
    run: (chain) => chain.deleteTable(),
  },
])

// Moving the cursor closes the open menu, so it never shows for another table.
const close = () => (open.value = false)
onMounted(() => props.editor.on('selectionUpdate', close))
onBeforeUnmount(() => props.editor.off('selectionUpdate', close))

function run(action) {
  action.run(props.editor.chain().focus()).run()
  open.value = false
}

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
