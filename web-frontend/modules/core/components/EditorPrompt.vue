<template>
  <component
    :is="component"
    v-if="component"
    :key="action"
    :workspace="workspace"
    :action="action"
    :label="label"
    :suggestions="suggestions"
    :parameters="parameters"
    @opened="$emit('opened')"
    @dismissed="$emit('dismissed')"
    @completed="$emit('completed', $event)"
  />
</template>

<script setup>
import { useEditorPrompt } from '@baserow/modules/core/composables/useEditorPrompt'

// Key the prompt by its edited record so switching records ends the old session.
const props = defineProps({
  suggestions: { type: Array, default: () => [] },
  label: { type: String, default: '' },
  action: { type: String, required: true },
  workspaceId: { type: Number, required: true },
  parameters: { type: Object, required: true },
})
defineEmits(['opened', 'dismissed', 'completed'])
const { workspace, component } = useEditorPrompt(() => props.workspaceId)
</script>
