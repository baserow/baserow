<template>
  <NodeViewWrapper class="docs-toggle" :class="{ 'docs-toggle--open': open }">
    <button
      type="button"
      class="docs-toggle__button"
      contenteditable="false"
      :aria-label="$t(open ? 'docsToggle.close' : 'docsToggle.open')"
      :aria-expanded="open"
      @mousedown.prevent
      @click="open = !open"
    >
      <i class="iconoir-nav-arrow-right" aria-hidden="true"></i>
    </button>
    <NodeViewContent class="docs-toggle__body" />
  </NodeViewWrapper>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { NodeViewContent, NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'

const props = defineProps(nodeViewProps)

// Each reader opens toggles for themselves, so this is never stored in the
// page. The node view lives on through edits, so it stays open while typing,
// and also when others edit the page.
const open = ref(false)

// Opens when the cursor goes into the hidden blocks, such as after Enter on
// the toggle's line, so what's typed is never hidden.
function onSelectionUpdate() {
  if (open.value) return
  const pos = props.getPos()
  if (typeof pos !== 'number') return
  const contentStart = pos + 1 + props.node.firstChild.nodeSize
  const contentEnd = pos + props.node.nodeSize - 1
  const { from } = props.editor.state.selection
  if (from > contentStart && from < contentEnd) open.value = true
}

onMounted(() => {
  props.editor.on('selectionUpdate', onSelectionUpdate)
  onSelectionUpdate()
})

onBeforeUnmount(() => {
  props.editor.off('selectionUpdate', onSelectionUpdate)
})
</script>
