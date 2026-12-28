<template>
  <BubbleMenu
    class="rich-text-editor__menu-container"
    :editor="editor"
    plugin-key="docsCommentBubble"
    :should-show="shouldShow"
    :options="{ strategy: 'fixed', placement: 'top', offset: 5 }"
  >
    <ul class="rich-text-editor__bubble-menu">
      <DocsCommentButton @comment="$emit('comment')" />
    </ul>
  </BubbleMenu>
</template>

<script setup>
import { BubbleMenu } from '@tiptap/vue-3/menus'

import DocsCommentButton from '@baserow/modules/docs/components/DocsCommentButton'

// The comment button on selected text, for people who can comment on a page
// but not edit it. Editors get it in the formatting menu.
defineProps({
  editor: { type: Object, required: true },
})
defineEmits(['comment'])

function shouldShow({ editor, state }) {
  const { empty, from, to } = state.selection
  return (
    !editor.isEditable &&
    !empty &&
    state.doc.textBetween(from, to, ' ', ' ').trim() !== ''
  )
}
</script>
