<template>
  <NodeViewWrapper class="docs-code-block">
    <div ref="header" class="docs-code-block__header" contenteditable="false">
      <button
        type="button"
        class="docs-code-block__language"
        :aria-label="$t('docsCodeBlock.language')"
        aria-haspopup="menu"
        :aria-expanded="open"
        :disabled="!editable"
        @mousedown.prevent
        @click="toggle"
      >
        {{ labelOf(current) }}
        <i
          v-if="editable"
          class="iconoir-nav-arrow-down"
          aria-hidden="true"
        ></i>
      </button>
      <div
        v-if="open"
        ref="menu"
        role="menu"
        class="docs-slash-menu docs-code-block__menu"
        :aria-label="$t('docsCodeBlock.language')"
        @keydown="onMenuKeyDown"
      >
        <button
          v-for="language in CODE_LANGUAGES"
          :key="language.value"
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          :class="{
            'docs-slash-menu__item--selected': language === current,
          }"
          @mousedown.prevent
          @click="choose(language)"
        >
          {{ labelOf(language) }}
        </button>
      </div>
    </div>
    <pre class="docs-code-block__pre" spellcheck="false"><NodeViewContent
      as="code"
      :class="`language-${current.value}`"
    /></pre>
  </NodeViewWrapper>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useNuxtApp } from '#imports'
import { NodeViewContent, NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'

import { onMenuKeyDown } from '@baserow/modules/docs/editor/tableActions'

const props = defineProps(nodeViewProps)

const { $i18n } = useNuxtApp()
const CODE_LANGUAGES = props.extension.options.languages
const header = ref(null)
const menu = ref(null)
const open = ref(false)
// `isEditable` isn't reactive, but `setEditable` emits `update`.
const editable = ref(props.editor.isEditable)
function syncEditable() {
  editable.value = props.editor.isEditable
  if (!editable.value) open.value = false
}

// Languages saved by another editor that aren't in the list show as plain.
const current = computed(
  () =>
    CODE_LANGUAGES.find((l) => l.value === props.node.attrs.language) ??
    CODE_LANGUAGES[0]
)

const labelOf = (language) =>
  language.label ?? $i18n.t('docsCodeBlock.plainText')

async function toggle(event) {
  open.value = editable.value && !open.value
  // From the keyboard the focus goes to the chosen language.
  if (open.value && event.detail === 0) {
    await nextTick()
    menu.value
      ?.querySelector('.docs-slash-menu__item--selected')
      ?.focus({ preventScroll: true })
  }
}

function close() {
  open.value = false
  props.editor.commands.focus()
}

function choose(language) {
  if (editable.value) props.updateAttributes({ language: language.value })
  close()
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
  if (open.value && !header.value?.contains(event.target)) open.value = false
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
