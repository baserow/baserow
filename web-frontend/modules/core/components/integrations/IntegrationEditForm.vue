<template>
  <form ref="form" @submit.prevent="submit">
    <FormGroup
      required
      small-label
      :label="$t('integrationEditForm.name')"
      class="margin-bottom-2"
      :error-message="getFirstErrorMessage('name')"
    >
      <FormInput
        v-model="values.name"
        required
        :placeholder="$t('integrationEditForm.namePlaceholder')"
        @blur="v$.values.name.$touch"
      />
    </FormGroup>

    <component
      :is="integrationType.formComponent"
      :application="application"
      :default-values="defaultValues"
      v-bind="
        integrationType.getFormProps({
          integrationName: values.name,
          serviceTypes,
        })
      "
      @created="$emit('created', $event)"
      @values-changed="$emit('type-values-changed', $event)"
    />
    <UsagePermissionsForm
      v-if="canManageUsagePermissions"
      v-model="values"
      small-label
      :workspace="application.workspace"
    />
  </form>
</template>

<script>
import UsagePermissionsForm from '@baserow/modules/core/components/settings/UsagePermissionsForm'
import { useVuelidate } from '@vuelidate/core'
import form from '@baserow/modules/core/mixins/form'
import { required, maxLength, helpers } from '@vuelidate/validators'

export default {
  components: { UsagePermissionsForm },
  mixins: [form],
  props: {
    application: {
      type: Object,
      required: true,
    },
    integrationType: {
      type: Object,
      required: true,
    },
    /**
     * The service types the integration is used for, so a form that connects
     * an account asks for what they need.
     */
    serviceTypes: {
      type: Array,
      required: false,
      default: () => [],
    },
  },
  emits: ['created', 'type-values-changed'],
  setup() {
    return { v$: useVuelidate({ $lazy: true }) }
  },
  data() {
    const isShared =
      this.application.type === 'shared' &&
      this.$featureFlagIsEnabled('usage_permissions', { instanceOnly: true })
    return {
      values: { name: '', ...(isShared ? { usage_permissions: null } : {}) },
      allowedValues: isShared ? ['name', 'usage_permissions'] : ['name'],
    }
  },
  computed: {
    canManageUsagePermissions() {
      return (
        this.$featureFlagIsEnabled('usage_permissions', {
          instanceOnly: true,
        }) &&
        this.application.type === 'shared' &&
        !this.hiddenFormFields.includes('usage_permissions') &&
        this.$hasPermission(
          'workspace.create_integration',
          this.application.workspace,
          this.application.workspace.id
        )
      )
    },
  },
  validations() {
    return {
      values: {
        name: {
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            required
          ),
          maxLength: helpers.withMessage(
            this.$t('error.maxLength', { max: 255 }),
            maxLength(255)
          ),
        },
      },
    }
  },
}
</script>
