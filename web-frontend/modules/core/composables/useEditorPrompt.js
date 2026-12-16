import { computed, toValue } from 'vue'
import { useStore } from 'vuex'

export function useEditorPrompt(workspaceId, creationType) {
  const store = useStore()
  const { $registry } = useNuxtApp()
  const workspace = computed(() =>
    store.getters['workspace/get'](toValue(workspaceId))
  )
  const component = computed(() => {
    if (!workspace.value) return null
    return Object.values($registry.getAll('plugin'))
      .map((plugin) =>
        plugin.getEditorPromptComponent(workspace.value, toValue(creationType))
      )
      .find(Boolean)
  })
  return { component, workspace }
}
