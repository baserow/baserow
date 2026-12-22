<template>
  <li
    ref="root"
    :title="$t('docsColorMenu.color')"
    class="rich-text-editor__bubble-menu-button docs-color-menu"
  >
    <button
      ref="button"
      type="button"
      :class="{ 'is-active': open }"
      :aria-label="$t('docsColorMenu.color')"
      aria-haspopup="menu"
      :aria-expanded="open"
      @mousedown.prevent
      @click.stop.prevent="open = !open"
    >
      <span :class="letterClass(current.textColor, current.textBackground)">
        A
      </span>
      <i class="iconoir-nav-arrow-down docs-color-menu__arrow"></i>
    </button>
    <div
      v-if="open"
      ref="popup"
      role="menu"
      class="docs-color-menu__popup"
      :aria-label="$t('docsColorMenu.color')"
    >
      <template v-for="mark in MARKS" :key="mark">
        <div :id="`${id}-${mark}`" class="docs-color-menu__label">
          {{ $t(`docsColorMenu.${mark}`) }}
        </div>
        <div
          role="group"
          class="docs-color-menu__row"
          :aria-labelledby="`${id}-${mark}`"
        >
          <button
            v-for="color in COLORS"
            :key="color ?? 'default'"
            v-tooltip="$t(`docsColor.${color ?? 'default'}`)"
            type="button"
            role="menuitemradio"
            :class="{ 'is-active': current[mark] === color }"
            :aria-label="$t(`docsColor.${color ?? 'default'}`)"
            :aria-checked="current[mark] === color"
            @mousedown.prevent
            @click.stop.prevent="setColor(mark, color)"
          >
            <span
              :class="
                mark === 'textColor'
                  ? letterClass(color, null)
                  : letterClass(null, color)
              "
            >
              A
            </span>
          </button>
        </div>
      </template>
    </div>
  </li>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'

import { DOCS_COLORS } from '@baserow/modules/docs/editor/colors'
import { useMenuInView } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  editor: { type: Object, required: true },
})

// The marks from `editor/textColor.js`. `null` removes the colour.
const MARKS = ['textColor', 'textBackground']
const COLORS = [null, ...DOCS_COLORS]

const id = useId()
const root = ref(null)
const button = ref(null)
const popup = ref(null)
const open = ref(false)
useMenuInView(popup, button)

const current = computed(() => ({
  textColor: props.editor.getAttributes('textColor').color ?? null,
  textBackground: props.editor.getAttributes('textBackground').color ?? null,
}))

const letterClass = (text, background) => [
  'docs-color-menu__letter',
  text && `docs-text-color--${text}`,
  background && `docs-text-background--${background}`,
]

function setColor(mark, color) {
  const chain = props.editor.chain().focus()
  ;(color ? chain.setMark(mark, { color }) : chain.unsetMark(mark)).run()
}

// Another selection or a click elsewhere closes the menu.
function close() {
  open.value = false
}

function onDocumentMouseDown(event) {
  if (open.value && !root.value?.contains(event.target)) close()
}

// Escape closes the menu and returns to the editor, with the text selected.
function onKeyDown(event) {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close()
    props.editor.commands.focus()
  }
}

onMounted(() => {
  props.editor.on('selectionUpdate', close)
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('keydown', onKeyDown, true)
})
onBeforeUnmount(() => {
  props.editor.off('selectionUpdate', close)
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('keydown', onKeyDown, true)
})
</script>
