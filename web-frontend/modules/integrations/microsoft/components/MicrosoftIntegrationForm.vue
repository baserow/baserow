<template>
  <div>
    <div v-if="configLoading" class="loading"></div>
    <template v-else>
      <FormGroup
        v-if="context.configured"
        :label="$t('microsoftIntegrationForm.clientMode')"
        class="margin-bottom-2"
      >
        <Dropdown v-model="values.client_mode">
          <DropdownItem
            :disabled="!context.configured"
            value="default"
            :name="$t('microsoftIntegrationForm.defaultClient')"
          />
          <DropdownItem
            value="custom"
            :name="$t('microsoftIntegrationForm.customClient')"
          />
        </Dropdown>
      </FormGroup>
      <template v-if="values.client_mode === 'custom'">
        <FormGroup
          :label="$t('microsoftIntegrationForm.clientId')"
          required
          class="margin-bottom-2"
          ><FormInput v-model="values.client_id"
        /></FormGroup>
        <FormGroup
          :label="
            savedIntegration?.has_client_secret
              ? $t('microsoftIntegrationForm.clientSecretKeep')
              : $t('microsoftIntegrationForm.clientSecret')
          "
          class="margin-bottom-2"
          ><FormInput
            v-model="values.client_secret"
            type="password"
            :placeholder="savedIntegration?.has_client_secret ? '••••••••' : ''"
            autocomplete="new-password"
        /></FormGroup>
      </template>
      <FormGroup
        :label="$t('microsoftIntegrationForm.redirectUri')"
        class="margin-bottom-2"
        ><code>{{ context.redirect_uri }}</code></FormGroup
      >
      <OAuthAccountForm
        v-if="savedIntegration && !clientChanged"
        :default-values="savedIntegration"
        :integration-type="integrationType"
        :application="application"
        :service-types="serviceTypes"
      >
        <template #account-detail="{ defaultValues: account, showsEmail }">
          <template v-if="account.account_type">
            <template v-if="showsEmail">·</template>
            {{
              account.account_type === 'personal'
                ? $t('microsoftIntegrationForm.personalAccount')
                : $t('microsoftIntegrationForm.workAccount')
            }}
          </template>
        </template>
      </OAuthAccountForm>
      <OAuthAccountForm
        v-else-if="!savedIntegration && values.client_mode === 'default'"
        :default-values="{ client_mode: 'default' }"
        :integration-type="integrationType"
        :integration-name="integrationName"
        :service-types="serviceTypes"
        :application="application"
        @created="emit('created', $event)"
      />
      <p v-else-if="!savedIntegration">
        {{ $t('microsoftIntegrationForm.saveFirst') }}
      </p>
      <p v-else>{{ $t('microsoftIntegrationForm.saveChanges') }}</p>
    </template>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref, toRef } from 'vue'
import { useForm } from '@baserow/modules/core/composables/useForm'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
import OAuthAccountService from '@baserow/modules/integrations/oauthAccount/services/oauthAccount'
const props = defineProps({
  defaultValues: { type: Object, default: () => ({}) },
  application: { type: Object, required: true },
  /** The name typed around this form, for an integration a sign-in creates. */
  integrationName: { type: String, default: '' },
  integrationType: { type: Object, default: null },
  /** The service types a sign-in asks permissions for. */
  serviceTypes: { type: Array, default: () => [] },
})
const emit = defineEmits(['values-changed', 'created'])
const { $store, $client, $registry } = useNuxtApp()
const values = reactive({
  client_mode: props.defaultValues.id ? 'default' : 'custom',
  client_id: '',
  client_secret: null,
})
const form = useForm({
  defaultValues: toRef(props, 'defaultValues'),
  values,
  allowedValues: ['client_mode', 'client_id', 'client_secret'],
  emit,
})
const originalGetFormValues = form.getFormValues.bind(form)
/**
 * Omit an untouched secret so saving other fields preserves its encrypted value.
 * The editor receives only the secret-presence flag, never the existing secret.
 */
const getFormValues = (...args) => {
  const result = originalGetFormValues(...args)
  if (result.client_secret === null || result.client_secret === '')
    delete result.client_secret
  return result
}
form.getFormValues = getFormValues
defineExpose({ ...form, getFormValues })
const savedIntegration = computed(
  () =>
    props.defaultValues.id &&
    $store.getters['integration/getIntegrations'](props.application).find(
      ({ id }) => id === props.defaultValues.id
    )
)
/**
 * Unsaved client edits hide account actions until the new credentials are saved.
 * A blank secret preserves the stored secret and does not count as an edit.
 */
const clientChanged = computed(
  () =>
    values.client_mode !== (savedIntegration.value?.client_mode ?? 'default') ||
    values.client_id !== (savedIntegration.value?.client_id ?? '') ||
    !!values.client_secret
)
const config = ref({})
const configLoading = ref(true)
const integrationType = computed(
  () => props.integrationType ?? $registry.get('integration', 'microsoft')
)
const context = computed(() => config.value)
onMounted(async () => {
  try {
    const { data } = await OAuthAccountService($client, 'microsoft').getConfig()
    config.value = data
    // Prefer the installation client for a new integration, without replacing
    // an existing configuration or custom credentials entered while loading.
    if (!data.configured) {
      values.client_mode = 'custom'
    } else if (
      data.configured &&
      !props.defaultValues.id &&
      !values.client_id &&
      !values.client_secret
    ) {
      values.client_mode = 'default'
    }
  } catch {
    /* Custom credentials remain available if instance configuration cannot load. */
  } finally {
    configLoading.value = false
  }
})
</script>
