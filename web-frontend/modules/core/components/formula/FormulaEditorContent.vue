<template>
  <EditorContent :editor="editor" />
</template>

<script setup>
import { watch } from 'vue'
import { EditorContent } from '@tiptap/vue-3'
import {
  formControlProps,
  useFormControl,
} from '@baserow/modules/core/composables/useFormControl'
import { setEditorAttributes } from '@baserow/modules/core/editor/setEditorAttributes'

// Only the active editor registers with the group. In raw mode the input
// supplied by the caller registers directly, including custom raw slots.
const props = defineProps({
  ...formControlProps,
  editor: { type: Object, default: null },
})
const attrs = useFormControl(props)
watch(
  [() => props.editor, attrs],
  ([editor, attributes]) => {
    setEditorAttributes(editor, { role: 'textbox', ...attributes })
  },
  { immediate: true }
)
</script>
