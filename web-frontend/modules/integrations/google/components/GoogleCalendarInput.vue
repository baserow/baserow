<template>
  <InjectedFormulaInput v-model="calendar" allow-raw-values>
    <template #raw-input="{ value, input, disabled, readOnly }">
      <Dropdown
        v-if="integration && !failed"
        :value="value"
        :disabled="disabled || readOnly"
        :loading="loading"
        show-search
        @input="input"
      >
        <DropdownItem value="primary" :name="$t('googleCalendar.primary')" />
        <DropdownItem
          v-for="item in choices"
          :key="item.id"
          :value="item.id"
          :name="item.name"
        />
      </Dropdown>
      <FormInput
        v-else
        :model-value="value"
        :disabled="disabled || readOnly"
        @update:model-value="input"
      />
    </template>
  </InjectedFormulaInput>
  <p v-if="failed">{{ $t('googleCalendar.loadFailed') }}</p>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import CalendarService from '@baserow/modules/integrations/google/services/calendar'

const props = defineProps({ integration: { type: Object, default: null } })
const calendar = defineModel({ type: Object, required: true })
const { $client } = useNuxtApp()
const items = ref([])
const loading = ref(false)
const failed = ref(false)

// A saved ID may be outside the first page or absent from the account's list.
const choices = computed(() => {
  const id = calendar.value.formula
  return id && id !== 'primary' && !items.value.some((item) => item.id === id)
    ? [{ id, name: id }, ...items.value]
    : items.value
})

/** Cancel an outstanding lookup when the account or input mode changes. */
async function loadCalendars([integrationId], previous, onCleanup) {
  items.value = []
  failed.value = false
  loading.value = Boolean(integrationId)
  if (!integrationId) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const { data } = await CalendarService($client).listCalendars(
      integrationId,
      controller.signal
    )
    if (!controller.signal.aborted) items.value = data
  } catch (error) {
    error.handler?.handled()
    if (!controller.signal.aborted) failed.value = true
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

// OAuth updates the existing integration in place, even when switching accounts.
watch(
  [() => props.integration?.id, () => props.integration?.connected_at],
  loadCalendars,
  { immediate: true }
)
</script>
