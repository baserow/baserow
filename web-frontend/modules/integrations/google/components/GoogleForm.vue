<template>
  <div class="oauth-client-form">
    <FormGroup
      v-if="context.configured || values.client_mode === 'default'"
      :label="$t('googleIntegration.signInThrough')"
      small-label
      required
      class="margin-bottom-2"
    >
      <div class="oauth-client-form__apps">
        <RadioCard
          value="default"
          :model-value="values.client_mode"
          :label="$t('googleIntegration.defaultClient')"
          @update:model-value="selectClientMode"
        >
          {{ $t('googleIntegration.defaultClientDescription') }}
        </RadioCard>
        <RadioCard
          value="custom"
          :model-value="values.client_mode"
          :label="$t('googleIntegration.customClient')"
          @update:model-value="selectClientMode"
        >
          {{ $t('googleIntegration.customClientDescription') }}
        </RadioCard>
      </div>
    </FormGroup>
    <template v-if="values.client_mode === 'custom'">
      <ButtonText
        v-if="ownAppSetUp"
        button-type="button"
        class="margin-bottom-2"
        @click.prevent="showSteps = !showSteps"
      >
        {{
          showSteps
            ? $t('googleIntegration.hideSetupSteps')
            : $t('googleIntegration.showSetupSteps')
        }}
      </ButtonText>
      <div v-if="showSteps" class="google-setup-steps margin-bottom-2">
        <h4 class="google-setup-steps__heading">
          {{ $t('googleIntegration.setupHeading') }}
        </h4>
        <p class="google-setup-steps__intro">
          {{ $t('googleIntegration.setupIntro') }}
        </p>
        <ol class="google-setup-steps__list">
          <li class="google-setup-steps__step">
            <div class="google-setup-steps__marker">1</div>
            <div class="google-setup-steps__body">
              <div class="google-setup-steps__row">
                <div class="google-setup-steps__text">
                  <div class="google-setup-steps__title">
                    {{ $t('googleIntegration.stepApiTitle') }}
                  </div>
                  <div class="google-setup-steps__description">
                    {{ $t('googleIntegration.stepApiDescription') }}
                  </div>
                </div>
                <Button
                  tag="a"
                  type="secondary"
                  icon="iconoir-open-new-window"
                  class="google-setup-steps__link"
                  :href="GMAIL_API_URL"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ $t('googleIntegration.stepApiButton') }}
                </Button>
              </div>
            </div>
          </li>
          <li class="google-setup-steps__step">
            <div class="google-setup-steps__marker">2</div>
            <div class="google-setup-steps__body">
              <div class="google-setup-steps__row">
                <div class="google-setup-steps__text">
                  <div class="google-setup-steps__title">
                    {{ $t('googleIntegration.stepAudienceTitle') }}
                  </div>
                  <div class="google-setup-steps__description">
                    {{ $t('googleIntegration.stepAudienceDescription') }}
                  </div>
                </div>
                <Button
                  tag="a"
                  type="secondary"
                  icon="iconoir-open-new-window"
                  class="google-setup-steps__link"
                  :href="AUDIENCE_URL"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ $t('googleIntegration.stepAudienceButton') }}
                </Button>
              </div>
              <div class="google-setup-steps__note">
                {{ $t('googleIntegration.stepAudienceNote') }}
              </div>
            </div>
          </li>
          <li class="google-setup-steps__step">
            <div class="google-setup-steps__marker">3</div>
            <div class="google-setup-steps__body">
              <div class="google-setup-steps__row">
                <div class="google-setup-steps__text">
                  <div class="google-setup-steps__title">
                    {{ $t('googleIntegration.stepClientTitle') }}
                  </div>
                  <div class="google-setup-steps__description">
                    {{ $t('googleIntegration.stepClientDescription') }}
                  </div>
                </div>
                <Button
                  tag="a"
                  type="secondary"
                  icon="iconoir-open-new-window"
                  class="google-setup-steps__link"
                  :href="CLIENTS_URL"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ $t('googleIntegration.stepClientButton') }}
                </Button>
              </div>
              <div class="oauth-client-form__redirect margin-top-1">
                <code class="oauth-client-form__redirect-uri">{{
                  context.redirect_uri
                }}</code>
                <button
                  type="button"
                  class="oauth-client-form__redirect-copy"
                  :title="$t('googleIntegration.copyRedirectUri')"
                  :aria-label="$t('googleIntegration.copyRedirectUri')"
                  @click="copyRedirectUri"
                >
                  <i class="iconoir-copy"></i>
                </button>
              </div>
              <div class="google-setup-steps__note">
                {{ $t('googleIntegration.stepClientNote') }}
              </div>
            </div>
          </li>
          <li class="google-setup-steps__step">
            <div class="google-setup-steps__marker">4</div>
            <div class="google-setup-steps__body">
              <div class="google-setup-steps__title">
                {{ $t('googleIntegration.stepCredentialsTitle') }}
              </div>
              <GoogleClientFields
                v-model:client-id="values.client_id"
                v-model:client-secret="values.client_secret"
                :has-client-secret="!!savedIntegration?.has_client_secret"
                class="margin-top-1"
              />
            </div>
          </li>
        </ol>
        <div class="google-setup-steps__info">
          <i class="google-setup-steps__info-icon iconoir-info-circle"></i>
          <span>{{ $t('googleIntegration.setupInfo') }}</span>
        </div>
      </div>
      <template v-else>
        <GoogleClientFields
          v-model:client-id="values.client_id"
          v-model:client-secret="values.client_secret"
          :has-client-secret="!!savedIntegration?.has_client_secret"
          class="margin-bottom-2"
        />
        <FormGroup
          :label="$t('googleIntegration.redirectUri')"
          small-label
          required
          :helper-text="$t('googleIntegration.redirectUriHelp')"
          class="margin-bottom-2"
        >
          <div class="oauth-client-form__redirect">
            <code class="oauth-client-form__redirect-uri">{{
              context.redirect_uri
            }}</code>
            <button
              type="button"
              class="oauth-client-form__redirect-copy"
              :title="$t('googleIntegration.copyRedirectUri')"
              :aria-label="$t('googleIntegration.copyRedirectUri')"
              @click="copyRedirectUri"
            >
              <i class="iconoir-copy"></i>
            </button>
          </div>
        </FormGroup>
      </template>
    </template>
    <FormGroup :label="$t('googleIntegration.account')" small-label required>
      <OAuthAccountForm
        v-if="savedIntegration && !clientChanged"
        :default-values="savedIntegration"
        :integration-type="integrationType"
        :application="application"
      />
      <OAuthAccountForm
        v-else-if="!savedIntegration && values.client_mode === 'default'"
        :default-values="{ client_mode: 'default' }"
        :integration-type="integrationType"
        :integration-name="integrationName"
        :service-types="serviceTypes"
        :application="application"
        @created="emit('created', $event)"
      />
      <p v-else-if="!savedIntegration" class="oauth-client-form__hint">
        {{ $t('googleIntegration.saveFirst') }}
      </p>
      <p v-else class="oauth-client-form__hint">
        {{ $t('googleIntegration.saveChanges') }}
      </p>
    </FormGroup>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { copyToClipboard } from '@baserow/modules/core/utils/clipboard'
import { useForm } from '@baserow/modules/core/composables/useForm'
import GoogleClientFields from '@baserow/modules/integrations/google/components/GoogleClientFields'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
import OAuthAccountService from '@baserow/modules/integrations/oauthAccount/services/oauthAccount'

// The Google Cloud Console pages the setup steps link to.
const GMAIL_API_URL =
  'https://console.cloud.google.com/apis/library/gmail.googleapis.com'
const AUDIENCE_URL = 'https://console.cloud.google.com/auth/audience'
const CLIENTS_URL = 'https://console.cloud.google.com/auth/clients'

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
  client_mode: 'custom',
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
const savedIntegration = computed(() =>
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
    values.client_mode !== savedIntegration.value?.client_mode ||
    values.client_id !== savedIntegration.value?.client_id ||
    !!values.client_secret
)
const config = ref({})
// An integration saved with its own app has done the setup in Google Cloud
// Console already, so it shows the steps only on request. Any other one, new or
// switching from Baserow's app, is set up for the first time and gets them.
const ownAppSetUp = Boolean(
  props.defaultValues.id &&
  props.defaultValues.client_mode === 'custom' &&
  props.defaultValues.client_id
)
const showSteps = ref(!ownAppSetUp)
const integrationType = computed(
  () => props.integrationType ?? $registry.get('integration', 'google')
)
const context = computed(() => config.value)
const { t } = useI18n()

/**
 * Once the installation's client is removed, a saved integration still using it
 * can only move to a custom client.
 */
const selectClientMode = (mode) => {
  if (mode === 'default' && !context.value.configured) return
  values.client_mode = mode
}

const copyRedirectUri = () => {
  copyToClipboard(context.value.redirect_uri)
  $store.dispatch('toast/info', {
    title: t('googleIntegration.redirectUriCopied'),
  })
}
onMounted(async () => {
  try {
    const { data } = await OAuthAccountService($client, 'google').getConfig()
    config.value = data
    // Prefer the installation client for a new integration, without replacing
    // an existing configuration or custom credentials entered while loading.
    if (
      data.configured &&
      !props.defaultValues.id &&
      !values.client_id &&
      !values.client_secret
    ) {
      values.client_mode = 'default'
    }
  } catch {
    /* The shared account form reports unavailable configuration. */
  }
})
</script>
