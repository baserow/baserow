<template>
  <form @submit.prevent>
    <FormGroup
      v-if="!hasParentIntegration"
      :label="$t('smtpEmailForm.integrationDropdownLabel')"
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
        :service-types="[serviceType.getType()]"
        :allow-editing="
          allowIntegrationEditing || application.type === 'database'
        "
      />
    </FormGroup>
    <template
      v-if="
        selectedIntegration &&
        (!selectedIntegration.connected ||
          serviceType.missingScope(selectedIntegration, service))
      "
    >
      <p class="margin-bottom-2">{{ $t('googleDocs.consentRequired') }}</p>
      <OAuthAccountForm
        :default-values="selectedIntegration"
        :integration-type="integrationType"
        :application="application"
        :service-types="[serviceType.getType()]"
      >
        <template #permission="{ signIn, signingIn, busy }">
          <Button :loading="signingIn" :disabled="busy" @click.prevent="signIn">
            {{ $t('googleDocs.allowAccess') }}
          </Button>
        </template>
      </OAuthAccountForm>
    </template>
    <p class="margin-bottom-2">{{ serviceType.description }}</p>
    <FormGroup
      v-for="field in serviceType.formulaFields"
      :key="field"
      :label="$t(`googleDocs.${field}`)"
      small-label
      :required="serviceType.isRequired(field)"
      class="margin-bottom-2"
    >
      <InjectedFormulaInput
        v-model="values[field]"
        allow-raw-values
        :textarea="['text', 'variables', 'replacement'].includes(field)"
        :placeholder="$t(`googleDocs.${field}`)"
      />
    </FormGroup>
  </form>
</template>
<script setup>
import { computed, inject, reactive, toRef, unref } from 'vue'
import { useForm } from '@baserow/modules/core/composables/useForm'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
const props = defineProps({
  defaultValues: { type: Object, default: () => ({}) },
  application: { type: Object, default: null },
  service: { type: Object, default: null },
  serviceType: { type: Object, default: null },
  allowIntegrationEditing: Boolean,
})
const emit = defineEmits(['values-changed'])
const { $store, $registry } = useNuxtApp()
const serviceType = computed(
  () => props.serviceType || $registry.get('service', props.service?.type)
)
// Builder data sources own the account selection in their parent form.
const dataSourceIntegrationId = inject('dataSourceIntegrationId', undefined)
const hasParentIntegration = dataSourceIntegrationId !== undefined
const values = reactive({
  ...(hasParentIntegration ? {} : { integration_id: null }),
  ...Object.fromEntries(
    serviceType.value.formulaFields.map((field) => [field, {}])
  ),
})
const form = useForm({
  defaultValues: toRef(props, 'defaultValues'),
  values,
  allowedValues: Object.keys(values),
  emit,
})
const getFormValues = form.getFormValues
defineExpose({ ...form, getFormValues })
const integrationType = $registry.get('integration', 'google')
const integrations = computed(() =>
  props.application
    ? $store.getters['integration/getIntegrations'](
        $store.getters['application/get'](props.application.id) ??
          props.application
      ).filter(({ type }) => type === 'google')
    : []
)
const selectedIntegration = computed(() =>
  integrations.value.find(
    ({ id }) =>
      id ===
      (hasParentIntegration
        ? unref(dataSourceIntegrationId)
        : values.integration_id)
  )
)
</script>
