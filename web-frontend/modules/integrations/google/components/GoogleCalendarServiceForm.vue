<template>
  <form @submit.prevent>
    <FormGroup
      :label="$t('googleCalendar.account')"
      small-label
      required
      class="margin-bottom-2"
    >
      <IntegrationDropdown
        v-if="application"
        v-model="values.integration_id"
        :application="application"
        :integrations="integrations"
        :integration-type="integrationType"
        :allow-editing="allowIntegrationEditing"
      />
    </FormGroup>
    <OAuthAccountForm
      v-if="
        selectedIntegration &&
        (!selectedIntegration.connected ||
          integrationType.getMissingScopes(selectedIntegration, service)
            .length > 0)
      "
      :default-values="selectedIntegration"
      :integration-type="integrationType"
      :application="application"
      :service-types="[serviceType.getType()]"
    />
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
      <InjectedFormulaInput v-model="values[field]" />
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
import { computed, reactive, toRef } from 'vue'
import { useForm } from '@baserow/modules/core/composables/useForm'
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
const values = reactive({
  integration_id: null,
  ...Object.fromEntries(
    serviceType.value.formulaFields.map((field) => [
      field,
      field === 'calendar_id' ? { formula: "'primary'" } : {},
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
const form = useForm({
  defaultValues: toRef(props, 'defaultValues'),
  values,
  allowedValues,
  emit,
})
const getFormValues = form.getFormValues
defineExpose({ ...form, getFormValues })
const integrations = computed(() =>
  props.application
    ? $store.getters['integration/getIntegrations'](props.application).filter(
        ({ type }) => type === 'google'
      )
    : []
)
const selectedIntegration = computed(() =>
  integrations.value.find(({ id }) => id === values.integration_id)
)
</script>
