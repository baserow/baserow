<template>
  <ul
    v-if="options.length > 1 || $slots.choices"
    class="choice-items choice-items--creation margin-bottom-1"
  >
    <li v-for="option in options" :key="option.value">
      <button
        type="button"
        class="choice-items__link"
        :class="{ active: method === option.value, disabled }"
        :aria-pressed="method === option.value"
        :disabled="disabled"
        @click="method = option.value"
      >
        <i class="choice-items__icon" :class="option.icon"></i>
        <span>{{ option.label }}</span>
        <i
          v-if="method === option.value"
          class="choice-items__icon-active iconoir-check-circle"
        ></i>
      </button>
    </li>
    <slot name="choices" />
  </ul>
  <component
    :is="component"
    v-if="component && method === 'kuma'"
    :workspace="promptWorkspace"
    :kind="kind"
    :database="database"
    @dismissed="method === 'kuma' && (method = '')"
    @handoff="$emit('close')"
  />
  <component
    :is="customForm"
    v-else-if="customForm"
    :workspace="workspace"
    @hidden="$emit('close')"
  />
  <slot v-else />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useEditorPrompt } from '@baserow/modules/core/composables/useEditorPrompt'

const props = defineProps({
  workspace: { type: Object, required: true },
  kind: { type: String, required: true },
  database: { type: Object, default: null },
  extraOptions: { type: Array, default: () => [] },
  manualLabel: { type: String, default: '' },
  disabled: Boolean,
})
defineEmits(['close'])
const method = defineModel({ type: String, default: '' })
const { t } = useI18n()
const { component, workspace: promptWorkspace } = useEditorPrompt(
  () => props.workspace.id,
  () => props.kind
)
const options = computed(() => {
  const choices = [
    {
      value: '',
      label: props.manualLabel || t('creationForm.manual'),
      icon: 'iconoir-copy',
    },
  ]
  if (component.value) {
    choices.push({
      value: 'kuma',
      label: t('creationForm.kuma'),
      icon: 'iconoir-sparks',
    })
  }
  return [...choices, ...props.extraOptions]
})
const customForm = computed(
  () =>
    props.extraOptions.find((option) => option.value === method.value)
      ?.component
)
</script>
