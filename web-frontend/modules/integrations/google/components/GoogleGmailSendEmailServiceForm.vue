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
        :service-types="[serviceType.getType()]"
      />
    </FormGroup>
    <template
      v-if="
        selectedIntegration && (!selectedIntegration.connected || missingScope)
      "
    >
      <OAuthAccountForm
        :default-values="selectedIntegration"
        :integration-type="integrationType"
        :application="application"
        :service-types="[serviceType.getType()]"
        class="margin-bottom-2"
      >
        <template #permission="{ signIn, signingIn, busy }">
          <div class="google-gmail-permission">
            <div class="google-gmail-permission__header">
              <img
                class="google-gmail-permission__image"
                :src="serviceType.image"
                alt=""
              />
              <span class="google-gmail-permission__name">
                {{ $t('googleGmail.permissionName') }}
              </span>
              <Badge color="yellow" rounded>
                {{ $t('googleGmail.permissionMissing') }}
              </Badge>
            </div>
            <p class="google-gmail-permission__help">
              {{ $t('googleGmail.permissionHelp') }}
            </p>
            <Button
              full-width
              :loading="signingIn"
              :disabled="busy"
              @click.prevent="signIn"
            >
              {{ $t('googleGmail.allowAccess') }}
            </Button>
          </div>
        </template>
      </OAuthAccountForm>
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
const serviceType = $registry.get('service', 'google_gmail_send_email')
const missingScope = computed(
  () =>
    selectedIntegration.value &&
    integrationType.getMissingScopes(selectedIntegration.value, props.service)
      .length > 0
)
</script>
