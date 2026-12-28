<template>
  <ApplicationForm
    :default-values="{ name: defaultName }"
    :workspace="workspace"
    :loading="loading"
    @submitted="$emit('submitted', $event)"
  >
    <div class="actions actions--right">
      <Button
        type="primary"
        size="large"
        :loading="loading"
        :disabled="loading"
      >
        {{ $t('action.add') }}
        {{ $filters.lowercase($registry.get('application', 'docs').getName()) }}
      </Button>
    </div>
  </ApplicationForm>
</template>

<script setup>
import ApplicationForm from '@baserow/modules/core/components/application/ApplicationForm'

defineProps({
  defaultName: { type: String, required: false, default: '' },
  loading: { type: Boolean, required: true },
  workspace: { type: Object, required: true },
})
defineEmits(['submitted'])
</script>
