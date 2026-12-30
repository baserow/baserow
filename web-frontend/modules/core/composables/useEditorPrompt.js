import { computed, toValue } from 'vue'
import { useStore } from 'vuex'

export function useEditorPrompt(workspaceId) {
  const store = useStore()
  const { $registry } = useNuxtApp()
  const workspace = computed(() =>
    store.getters['workspace/get'](toValue(workspaceId))
  )
  const component = computed(() => {
    if (!workspace.value) return null
    return Object.values($registry.getAll('plugin'))
      .map((plugin) => plugin.getEditorPromptComponent(workspace.value))
      .find(Boolean)
  })
  return { component, workspace }
}
