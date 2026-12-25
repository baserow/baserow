<template>
  <form @submit.prevent>
    <FormGroup
      v-if="!service?.page_id"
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
    <OAuthAccountForm
      v-if="
        selected &&
        (!selected.connected || serviceType.missingScope(selected, service))
      "
      :default-values="selected"
      :integration-type="integrationType"
      :application="application"
      :service-types="[serviceType.getType()]"
      class="margin-bottom-2"
    >
      <template #permission="{ signIn, signingIn, busy }">
        <p>{{ $t('googleDrive.permissionRequired') }}</p>
        <Button :loading="signingIn" :disabled="busy" @click.prevent="signIn">
          {{ $t('googleDrive.grant') }}
        </Button>
      </template>
    </OAuthAccountForm>
    <p v-if="serviceType.isTrigger">{{ $t('googleDrive.triggerHelp') }}</p>
    <p v-if="serviceType.getType() === 'google_drive_new_file'">
      {{ $t('googleDrive.createdHelp') }}
    </p>
    <p v-if="serviceType.getType() === 'google_drive_updated_file'">
      {{ $t('googleDrive.updatedHelp') }}
    </p>
    <p v-if="serviceType.fields.includes('drive_id')">
      {{ $t('googleDrive.readHelp') }}
    </p>
    <p v-if="serviceType.requiredScope === 'drive.file'">
      {{ $t('googleDrive.writeHelp') }}
    </p>
    <p v-if="serviceType.requiredScope === 'drive.readonly'">
      {{ $t('googleDrive.contentHelp') }}
    </p>
    <FormGroup
      v-for="field in serviceType.fields"
      :key="field"
      :label="$t(`googleDrive.${field}`)"
      small-label
      :required="serviceType.requiredFields.includes(field)"
      class="margin-bottom-2"
    >
      <FormInput
        v-if="serviceType.isTrigger"
        v-model="values[field]"
        :maxlength="255"
        :placeholder="hint(field)"
      />
      <InjectedFormulaInput
        v-else
        v-model="values[field]"
        :placeholder="hint(field)"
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
  serviceType: { type: Object, required: true },
  allowIntegrationEditing: Boolean,
})
const emit = defineEmits(['values-changed'])
const { $store, $registry, $i18n } = useNuxtApp()
const integrationType = $registry.get('integration', 'google')
const values = reactive({
  integration_id: null,
  ...Object.fromEntries(
    props.serviceType.fields.map((field) => [
      field,
      props.serviceType.isTrigger ? '' : {},
    ])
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
const integrations = computed(() =>
  props.application
    ? $store.getters['integration/getIntegrations'](
        $store.getters['application/get'](props.application.id) ??
          props.application
      ).filter(({ type }) => type === 'google')
    : []
)
const selected = computed(() =>
  integrations.value.find(({ id }) => id === values.integration_id)
)
const hint = (field) =>
  field === 'mime_type' ? $i18n.t('googleDrive.mimeHint') : ''
</script>
