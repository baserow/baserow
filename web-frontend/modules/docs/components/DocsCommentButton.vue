<template>
  <li
    v-tooltip="$t('docsComments.comment')"
    class="rich-text-editor__bubble-menu-button"
  >
    <button
      type="button"
      :aria-label="$t('docsComments.comment')"
      @mousedown.prevent
      @click.stop.prevent="comment($event)"
    >
      <i class="iconoir-chat-bubble-empty"></i>
    </button>
  </li>
</template>

<script setup>
// Starts a comment on the selected text, in the editor's formatting menu.
const emit = defineEmits(['comment'])

function comment(event) {
  // The menu hides under the pointer, so the tooltip gets no mouseleave.
  event.currentTarget.closest('li').tooltipClose?.()
  emit('comment')
}
</script>
