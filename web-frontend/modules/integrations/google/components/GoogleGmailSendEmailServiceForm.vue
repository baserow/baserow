<template>
  <form @submit.prevent>
    <FormGroup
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
        :allow-editing="allowIntegrationEditing"
      />
    </FormGroup>
    <template
      v-if="
        selectedIntegration &&
        (!selectedIntegration.connected ||
          integrationType.getMissingScopes(selectedIntegration, service)
            .length > 0)
      "
    >
      <p>{{ $t('googleGmail.consentRequired') }}</p>
      <OAuthAccountForm
        :default-values="selectedIntegration"
        :integration-type="integrationType"
        :application="application"
        :service-types="['google_gmail_send_email']"
      />
    </template>
    <FormGroup
      v-for="field in fields"
      :key="field.name"
      :label="$t(field.label)"
      small-label
      :required="field.name === 'to_emails'"
      class="margin-bottom-2"
    >
      <InjectedFormulaInput
        v-model="values[field.name]"
        :placeholder="$t(`${field.label}Placeholder`)"
      />
    </FormGroup>
    <FormGroup
      :label="$t('smtpEmailForm.bodyType')"
      small-label
      class="margin-bottom-2"
    >
      <Dropdown v-model="values.body_type">
        <DropdownItem value="plain" :name="$t('smtpEmailForm.bodyTypePlain')" />
        <DropdownItem value="html" :name="$t('smtpEmailForm.bodyTypeHtml')" />
      </Dropdown>
    </FormGroup>
    <FormGroup
      :label="$t('smtpEmailForm.body')"
      small-label
      class="margin-bottom-2"
    >
      <InjectedFormulaInput
        v-model="values.body"
        :placeholder="$t('smtpEmailForm.bodyPlaceholder')"
        textarea
      />
    </FormGroup>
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
  service: { type: Object, default: null },
  allowIntegrationEditing: Boolean,
})
const emit = defineEmits(['values-changed'])
const { $store, $registry } = useNuxtApp()
const fields = [
  { name: 'to_emails', label: 'smtpEmailForm.toEmails' },
  { name: 'cc_emails', label: 'smtpEmailForm.ccEmails' },
  { name: 'bcc_emails', label: 'smtpEmailForm.bccEmails' },
  { name: 'subject', label: 'smtpEmailForm.subject' },
]
const values = reactive({
  integration_id: null,
  to_emails: {},
  cc_emails: {},
  bcc_emails: {},
  subject: {},
  body: {},
  body_type: 'plain',
})
const form = useForm({
  defaultValues: toRef(props, 'defaultValues'),
  values,
  allowedValues: [
    'integration_id',
    ...fields.map(({ name }) => name),
    'body_type',
    'body',
  ],
  emit,
})
const getFormValues = form.getFormValues
defineExpose({ ...form, getFormValues })
const integrationType = $registry.get('integration', 'google')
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
