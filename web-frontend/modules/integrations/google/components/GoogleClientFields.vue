<template>
  <div class="oauth-client-form__client-fields">
    <FormGroup :label="$t('googleIntegration.clientId')" small-label required>
      <FormInput
        v-model="clientId"
        :placeholder="$t('googleIntegration.clientIdPlaceholder')"
      />
    </FormGroup>
    <FormGroup
      :label="
        hasClientSecret
          ? $t('googleIntegration.clientSecretKeep')
          : $t('googleIntegration.clientSecret')
      "
      small-label
      required
    >
      <FormInput
        v-model="clientSecret"
        type="password"
        :placeholder="
          hasClientSecret
            ? '••••••••'
            : $t('googleIntegration.clientSecretPlaceholder')
        "
        autocomplete="new-password"
      />
    </FormGroup>
  </div>
</template>
<script setup>
/**
 * The Client ID and client secret of an own Google app, shared by the setup
 * steps and the compact form so both always ask for them the same way.
 */
defineProps({
  /** A secret is stored already, so leaving the field empty keeps it. */
  hasClientSecret: { type: Boolean, default: false },
})
const clientId = defineModel('clientId', { type: String, default: '' })
const clientSecret = defineModel('clientSecret', {
  type: [String, null],
  default: null,
})
</script>
