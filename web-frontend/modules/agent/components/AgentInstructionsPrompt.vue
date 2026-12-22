<template>
  <EditorPrompt
    :workspace-id="workspaceId"
    :can-chat="$route.meta.sidebarType !== SIDEBAR_TYPES.ALL_WORKSPACES"
    :label="name"
    action="generate_agent_instructions"
    :link-label="t('agent.writeInstructions')"
    :title="t('agent.writeInstructions')"
    :placeholder="t('agent.instructionRequest')"
    :suggestions="suggestions"
    :parameters="{
      workspace_id: workspaceId,
      agent_name: name,
      draft: { instructions: instructions || '' },
    }"
    @completed="$emit('update:instructions', $event.draft.instructions)"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import sampleSize from 'lodash/sampleSize'
import { SIDEBAR_TYPES } from '@baserow/modules/core/utils/constants'
import EditorPrompt from '@baserow/modules/core/components/EditorPrompt'
import { SETUP_SUGGESTIONS } from '@baserow/modules/agent/utils/agentSetup'

const props = defineProps({
  name: { type: String, required: true },
  workspaceId: { type: Number, required: true },
  instructions: { type: String, default: '' },
})
defineEmits(['update:instructions'])
const { t } = useI18n()
const suggestions = computed(() =>
  props.instructions?.trim()
    ? ['clarifySteps', 'askWhenUncertain', 'defineOutput'].map((key) =>
        t('agent.' + key)
      )
    : sampleSize(SETUP_SUGGESTIONS, 3).map((example) => t(example.labelKey))
)
</script>
