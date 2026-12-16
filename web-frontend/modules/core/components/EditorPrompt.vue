<template>
  <component
    :is="component"
    v-if="component"
    :workspace="workspace"
    can-chat
    icon-only
  />
</template>

<script setup>
import { useEditorPrompt } from '@baserow/modules/core/composables/useEditorPrompt'

const props = defineProps({ workspaceId: { type: Number, required: true } })
const { component, workspace } = useEditorPrompt(() => props.workspaceId)
</script>
