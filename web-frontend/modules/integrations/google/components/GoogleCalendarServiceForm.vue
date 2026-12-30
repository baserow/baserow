<template>
  <form @submit.prevent>
    <FormGroup
      :label="$t('googleCalendar.account')"
      small-label
      required
      class="margin-bottom-2"
    >
      <IntegrationDropdown
        v-if="currentApplication"
        :model-value="values.integration_id"
        :service-types="serviceTypes"
        :application="currentApplication"
        :integrations="integrations"
        :integration-type="integrationType"
        :allow-editing="allowIntegrationEditing"
        @update:model-value="selectIntegration"
      />
    </FormGroup>
    <OAuthAccountForm
      v-if="selectedIntegration && (needsAccess || needsCalendarList)"
      :default-values="selectedIntegration"
      :integration-type="integrationType"
      :application="currentApplication"
      :service-types="serviceTypes"
    >
      <template #permission="{ signIn, signingIn, busy }">
        <p v-if="!needsAccess">{{ $t('googleCalendar.optionalAccess') }}</p>
        <Button
          type="secondary"
          :loading="signingIn"
          :disabled="busy"
          @click.prevent="signIn"
        >
          {{ $t('googleCalendar.grantAccess') }}
        </Button>
      </template>
    </OAuthAccountForm>
    <p>{{ $t('googleCalendar.help') }}</p>
    <p v-if="operation === 'update_event'">
      {{ $t('googleCalendar.patchHelp') }}
    </p>
    <p v-if="['update_event', 'delete_event'].includes(operation)">
      {{ $t('googleCalendar.recurrenceHelp') }}
    </p>
    <FormGroup
      v-for="field in serviceType.formulaFields"
      :key="field"
      :label="
        $t(
          `googleCalendar.${field === 'description' ? 'descriptionField' : field}`
        )
      "
      small-label
      class="margin-bottom-2"
    >
      <GoogleCalendarInput
        v-if="field === 'calendar_id'"
        v-model="values.calendar_id"
        :integration="pickerIntegration"
      />
      <InjectedFormulaInput v-else v-model="values[field]" />
    </FormGroup>
    <template v-if="['create_event', 'update_event'].includes(operation)">
      <Checkbox v-model="values.all_day" class="margin-bottom-2">{{
        $t('googleCalendar.all_day')
      }}</Checkbox>
    </template>
    <template
      v-if="
        ['create_event', 'update_event', 'delete_event'].includes(operation)
      "
    >
      <FormGroup
        :label="$t('googleCalendar.send_updates')"
        small-label
        class="margin-bottom-2"
      >
        <Dropdown v-model="values.send_updates">
          <DropdownItem
            v-for="option in ['all', 'externalOnly', 'none']"
            :key="option"
            :value="option"
            :name="$t(`googleCalendar.${option}`)"
          />
        </Dropdown>
      </FormGroup>
      <p>{{ $t('googleCalendar.notificationsHelp') }}</p>
    </template>
    <template v-if="operation.startsWith('list_')">
      <FormGroup
        :label="$t('googleCalendar.page_size')"
        small-label
        class="margin-bottom-2"
      >
        <FormInput
          v-model="values.page_size"
          type="number"
          :min="1"
          :max="250"
        />
      </FormGroup>
      <p>{{ $t('googleCalendar.paginationHelp') }}</p>
    </template>
    <Checkbox
      v-if="operation === 'list_events'"
      v-model="values.single_events"
      >{{ $t('googleCalendar.single_events') }}</Checkbox
    >
  </form>
</template>
<script setup>
import { computed, reactive } from 'vue'
import { useForm } from '@baserow/modules/core/composables/useForm'
import GoogleCalendarInput from './GoogleCalendarInput'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'

const props = defineProps({
  defaultValues: { type: Object, default: () => ({}) },
  application: { type: Object, default: null },
  service: { type: Object, required: true },
  serviceType: { type: Object, required: true },
  allowIntegrationEditing: Boolean,
})
const emit = defineEmits(['values-changed'])
const { $registry, $store } = useNuxtApp()
const serviceType = computed(() => props.serviceType)
const operation = computed(() => serviceType.value.operation)
const integrationType = $registry.get('integration', 'google')
const primaryCalendar = () => ({ formula: 'primary', mode: 'raw' })
const values = reactive({
  integration_id: null,
  ...Object.fromEntries(
    serviceType.value.formulaFields.map((field) => [
      field,
      field === 'calendar_id' ? primaryCalendar() : {},
    ])
  ),
  ...(['create_event', 'update_event'].includes(operation.value)
    ? { all_day: false }
    : {}),
  ...(['create_event', 'update_event', 'delete_event'].includes(operation.value)
    ? { send_updates: 'all' }
    : {}),
  ...(operation.value.startsWith('list_') ? { page_size: 100 } : {}),
  ...(operation.value === 'list_events' ? { single_events: true } : {}),
})
const allowedValues = computed(() => [
  'integration_id',
  ...serviceType.value.formulaFields,
  ...(['create_event', 'update_event'].includes(operation.value)
    ? ['all_day']
    : []),
  ...(['create_event', 'update_event', 'delete_event'].includes(operation.value)
    ? ['send_updates']
    : []),
  ...(operation.value.startsWith('list_') ? ['page_size'] : []),
  ...(operation.value === 'list_events' ? ['single_events'] : []),
])
// Initialize server-created actions without emitting a change on mount.
const defaultValues = computed(() => {
  const calendar = props.defaultValues.calendar_id
  if (calendar?.mode === 'simple' && !calendar.formula) {
    return { ...props.defaultValues, calendar_id: primaryCalendar() }
  }
  return props.defaultValues
})
const form = useForm({
  defaultValues,
  values,
  allowedValues,
  emit,
})
const getFormValues = form.getFormValues
defineExpose({ ...form, getFormValues })
// The editor can retain its original application after the store replaces it.
const currentApplication = computed(() =>
  props.application
    ? ($store.getters['application/get'](props.application.id) ??
      props.application)
    : null
)
const integrations = computed(() =>
  currentApplication.value
    ? $store.getters['integration/getIntegrations'](
        currentApplication.value
      ).filter(({ type }) => type === 'google')
    : []
)
const selectedIntegration = computed(() =>
  integrations.value.find(({ id }) => id === values.integration_id)
)
const usePicker = computed(() => values.calendar_id?.mode === 'raw')
const serviceTypes = computed(() =>
  usePicker.value
    ? [serviceType.value.getType(), 'google_calendar_list_calendars']
    : [serviceType.value.getType()]
)
const listScope =
  'https://www.googleapis.com/auth/calendar.calendarlist.readonly'
const needsCalendarList = computed(
  () =>
    usePicker.value && !selectedIntegration.value?.scopes?.includes(listScope)
)
const needsAccess = computed(() => {
  // Unsaved database actions have no serialized service yet.
  const scope =
    operation.value === 'list_calendars'
      ? listScope
      : 'https://www.googleapis.com/auth/calendar.events'
  return (
    !selectedIntegration.value?.connected ||
    integrationType.getMissingScopes(selectedIntegration.value, {
      required_scopes: props.service.required_scopes ?? [scope],
    }).length > 0
  )
})
const pickerIntegration = computed(() =>
  integrationType.isEnabled() &&
  usePicker.value &&
  !needsCalendarList.value &&
  !needsAccess.value
    ? selectedIntegration.value
    : null
)

function selectIntegration(id) {
  if (
    values.integration_id &&
    values.integration_id !== id &&
    usePicker.value
  ) {
    values.calendar_id = primaryCalendar()
  }
  values.integration_id = id
}
</script>
