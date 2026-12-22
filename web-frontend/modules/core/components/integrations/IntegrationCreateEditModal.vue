<template>
  <Modal ref="modal" @show="shown">
    <h2 class="box__title">
      {{
        create
          ? $t('integrationCreateEditModal.createTitle')
          : $t('integrationCreateEditModal.editTitle')
      }}
    </h2>
    <div v-if="actualIntegrationType">
      <Alert v-if="actualIntegrationType.warning" type="warning">
        <template #title>{{
          $t('integrationCreateEditModal.warningTitle')
        }}</template>
        <p>{{ actualIntegrationType.warning }}</p>
      </Alert>

      <IntegrationEditForm
        ref="form"
        :application="application"
        :default-values="create ? getDefaultIntegrationValues() : integration"
        :integration-type="actualIntegrationType"
        :service-types="serviceTypes"
        :hidden-form-fields="
          create && actualIntegrationType.createsItself
            ? ['usage_permissions', 'edit_permissions']
            : []
        "
        @submitted="submit"
        @created="createdBySelf"
        @type-values-changed="typeValues = $event"
      />

      <Error :error="error"></Error>

      <div v-if="!createsItself" class="actions actions--right">
        <Button
          size="large"
          :loading="loading"
          :disabled="loading"
          @click.prevent="$refs.form.submit()"
        >
          {{ create ? $t('action.create') : $t('action.save') }}
        </Button>
      </div>
    </div>
    <p v-else class="integration-settings__description">
      {{ $t('integrationDropdown.restricted') }}
    </p>
  </Modal>
</template>

<script>
import { mapActions } from 'vuex'
import error from '@baserow/modules/core/mixins/error'
import modal from '@baserow/modules/core/mixins/modal'
import IntegrationEditForm from '@baserow/modules/core/components/integrations/IntegrationEditForm'
import { getNextAvailableNameInSequence } from '@baserow/modules/core/utils/string'
import { ResponseErrorMessage } from '@baserow/modules/core/plugins/clientHandler'

export default {
  components: { IntegrationEditForm },
  mixins: [modal, error],
  props: {
    application: {
      type: Object,
      required: true,
    },
    integration: {
      type: Object,
      required: false,
      default: null,
    },
    integrationType: {
      type: Object,
      required: false,
      default: null,
    },
    create: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * The service types the integration is used for. See
     * `IntegrationEditForm`.
     */
    serviceTypes: {
      type: Array,
      required: false,
      default: () => [],
    },
    /**
     * Values a new integration starts with instead of the defaults of its
     * type, like ones taken from where it's going to be used.
     */
    prefillValues: {
      type: Object,
      required: false,
      default: null,
    },
  },
  emits: ['created'],
  data() {
    return { loading: false, initialValues: null, typeValues: null }
  },
  computed: {
    actualIntegrationType() {
      if (this.create) {
        return this.integrationType
      }
      return this.integration?.can_edit === false ||
        this.integration?.can_associate === false ||
        !this.integration?.type
        ? null
        : this.$registry.get('integration', this.integration.type)
    },
    /**
     * Whether the form creates the integration, instead of the create button,
     * with the values the type's form has now.
     */
    createsItself() {
      return (
        this.create &&
        this.actualIntegrationType.createsItselfWith(
          this.typeValues ?? this.getDefaultIntegrationValues()
        )
      )
    },
    integrations() {
      return this.$store.getters['integration/getIntegrations'](
        this.application
      )
    },
  },
  methods: {
    ...mapActions({
      actionUpdateIntegration: 'integration/update',
      actionCreateIntegration: 'integration/create',
    }),

    async shown() {
      this.hideError()
      this.typeValues = null
      await this.$nextTick()
      this.initialValues = this.$refs.form?.getFormValues() ?? null
      this.typeValues = this.initialValues
    },
    getDefaultIntegrationValues() {
      const name = getNextAvailableNameInSequence(
        this.actualIntegrationType.name,
        this.integrations.map(({ name }) => name)
      )

      return {
        name,
        ...this.actualIntegrationType.getDefaultValues(),
        ...this.prefillValues,
      }
    },
    /**
     * The integration's own form created it, e.g. after a sign-in, and stored
     * it already.
     */
    createdBySelf(integration) {
      this.$emit('created', integration)
      this.hide()
    },
    async submit(values) {
      this.loading = true
      this.hideError()
      try {
        if (this.create) {
          const newIntegration = await this.actionCreateIntegration({
            application: this.application,
            integrationType: this.actualIntegrationType.type,
            values,
          })
          this.$emit('created', newIntegration)
        } else {
          const differences = this.actualIntegrationType.getUpdatedValues(
            values,
            this.initialValues
          )
          if (Object.keys(differences).length > 0) {
            await this.actionUpdateIntegration({
              application: this.application,
              integrationId: this.integration.id,
              values: differences,
            })
          }
        }
        this.hide()
      } catch (error) {
        this.handleError(error, 'integration', {
          ERROR_INTEGRATION_EDITOR_SELF_EXCLUSION: new ResponseErrorMessage(
            this.$t('usagePermissions.selfExclusionTitle'),
            this.$t('usagePermissions.selfExclusionMessage')
          ),
          ERROR_INTEGRATION_CREDENTIAL_REQUIRED: new ResponseErrorMessage(
            this.$t('integrationCreateEditModal.credentialRequiredTitle'),
            this.$t('integrationCreateEditModal.credentialRequiredMessage')
          ),
        })
      }
      this.loading = false
    },
  },
}
</script>
