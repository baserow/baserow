<template>
  <NodeViewWrapper
    class="docs-callout"
    :class="`docs-callout--${node.attrs.color}`"
  >
    <div ref="aside" class="docs-callout__aside" contenteditable="false">
      <button
        type="button"
        class="docs-callout__icon"
        :aria-label="$t('docsCallout.options')"
        aria-haspopup="menu"
        :aria-expanded="open"
        :disabled="!editable"
        @mousedown.prevent
        @click="toggle"
      >
        {{ node.attrs.icon }}
      </button>
      <div
        v-if="open"
        role="menu"
        class="docs-slash-menu docs-callout__menu"
        :aria-label="$t('docsCallout.options')"
      >
        <div class="docs-callout__menu-label">{{ $t('docsCallout.icon') }}</div>
        <div class="docs-callout__choices">
          <button
            v-for="icon in ICONS"
            :key="icon"
            type="button"
            role="menuitemradio"
            class="docs-callout__choice"
            :class="{
              'docs-callout__choice--active': icon === node.attrs.icon,
            }"
            :aria-checked="icon === node.attrs.icon"
            @mousedown.prevent
            @click="set({ icon })"
          >
            {{ icon }}
          </button>
        </div>
        <div class="docs-callout__menu-label">
          {{ $t('docsCallout.color') }}
        </div>
        <div class="docs-callout__choices">
          <button
            v-for="color in DOCS_COLORS"
            :key="color"
            v-tooltip="$t(`docsColor.${color}`)"
            type="button"
            role="menuitemradio"
            class="docs-callout__choice docs-callout__swatch"
            :class="[
              `docs-callout--${color}`,
              { 'docs-callout__choice--active': color === node.attrs.color },
            ]"
            :aria-label="$t(`docsColor.${color}`)"
            :aria-checked="color === node.attrs.color"
            @mousedown.prevent
            @click="set({ color })"
          ></button>
        </div>
      </div>
    </div>
    <NodeViewContent class="docs-callout__content" />
  </NodeViewWrapper>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { NodeViewContent, NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'

import { DOCS_COLORS } from '@baserow/modules/docs/editor/colors'

const ICONS = ['💡', '📌', 'ℹ️', '⚠️', '❗', '✅', '❌', '🔥', '📝', '🚀']

const props = defineProps(nodeViewProps)

const aside = ref(null)
const open = ref(false)
// `isEditable` isn't reactive, but `setEditable` emits `update`.
const editable = ref(props.editor.isEditable)
function syncEditable() {
  editable.value = props.editor.isEditable
  if (!editable.value) open.value = false
}

function toggle() {
  open.value = editable.value && !open.value
}

function close() {
  open.value = false
  props.editor.commands.focus()
}

function set(attributes) {
  if (editable.value) props.updateAttributes(attributes)
}

// Escape closes the menu, also while the focus stays in the page.
function onKeyDown(event) {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close()
  }
}

function onDocumentMouseDown(event) {
  if (open.value && !aside.value?.contains(event.target)) open.value = false
}

onMounted(() => {
  props.editor.on('update', syncEditable)
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('keydown', onKeyDown, true)
})

onBeforeUnmount(() => {
  props.editor.off('update', syncEditable)
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('keydown', onKeyDown, true)
})
</script>
