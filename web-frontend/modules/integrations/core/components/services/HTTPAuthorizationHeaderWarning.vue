<template>
  <div>
    <!-- Its spacing is set by the form it's placed in. -->
    <Alert type="warning" class="margin-top-0 margin-bottom-0">
      <template #title>{{
        $t('httpAuthorizationHeaderWarning.title')
      }}</template>
      <p>
        {{
          integrationSelected
            ? $t('httpAuthorizationHeaderWarning.descriptionWithIntegration')
            : $t('httpAuthorizationHeaderWarning.description')
        }}
      </p>
      <template #actions>
        <button
          v-if="!integrationSelected"
          type="button"
          class="alert__actions-button-text"
          @click="useHTTPAuthentication"
        >
          {{ $t('httpAuthorizationHeaderWarning.useHTTPAuthentication') }}
        </button>
        <button
          type="button"
          class="alert__actions-button-text alert__actions-button-text--normal"
          @click="emit('keep')"
        >
          {{ $t('httpAuthorizationHeaderWarning.keepAsHeader') }}
        </button>
      </template>
    </Alert>
    <IntegrationCreateEditModal
      v-if="!integrationSelected"
      ref="modal"
      :application="application"
      :integration-type="integrationType"
      :prefill-values="prefillValues"
      create
      @created="emit('created', $event)"
    />
  </div>
</template>

<script setup>
/**
 * Warns that anyone who can edit the application can read the `Authorization`
 * header of a request, and offers to move its key into a new HTTP
 * authentication, filled in from the request.
 */
import { ref } from 'vue'
import IntegrationCreateEditModal from '@baserow/modules/core/components/integrations/IntegrationCreateEditModal'
import { HTTPAuthIntegrationType } from '@baserow/modules/integrations/core/integrationTypes'
import { getHTTPAuthPrefillValues } from '@baserow/modules/integrations/core/utils/httpAuth'

const props = defineProps({
  application: {
    type: Object,
    required: true,
  },
  /**
   * The URL of the request, a formula value.
   */
  url: {
    type: Object,
    required: false,
    default: () => ({}),
  },
  /**
   * The `Authorization` header row of the request.
   */
  header: {
    type: Object,
    required: true,
  },
  /**
   * Whether the request already uses an HTTP authentication. Its key goes
   * there, so no other one is offered: it would replace it.
   */
  integrationSelected: {
    type: Boolean,
    required: false,
    default: false,
  },
})

// `created` gets the new integration, `keep` dismisses the warning.
const emit = defineEmits(['created', 'keep'])

const { $registry } = useNuxtApp()
const integrationType = $registry.get(
  'integration',
  HTTPAuthIntegrationType.getType()
)

const modal = ref(null)
const prefillValues = ref(null)

/**
 * The values are taken when the modal opens, as its form only reads them then.
 */
const useHTTPAuthentication = () => {
  prefillValues.value = getHTTPAuthPrefillValues(props.url, props.header)
  modal.value.show()
}
</script>
