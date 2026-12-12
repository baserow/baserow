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
import { computed } from 'vue'
import { useStore } from 'vuex'

const props = defineProps({ workspaceId: { type: Number, required: true } })
const store = useStore()
const { $registry } = useNuxtApp()
const workspace = computed(() =>
  store.getters['workspace/get'](props.workspaceId)
)
const component = computed(
  () =>
    workspace.value &&
    Object.values($registry.getAll('plugin'))
      .map((plugin) => plugin.getEditorPromptComponent(workspace.value))
      .find(Boolean)
)
</script>
