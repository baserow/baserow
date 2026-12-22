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
      with-edit-permissions
      :error-message="getFirstErrorMessage('edit_permissions')"
      small-label
      :workspace="application.workspace"
      :scope="permissionScope"
      :current-user="$store.getters['auth/getUserObject']"
    />
  </form>
</template>

<script>
import { UserSubjectType } from '@baserow/modules/core/subjectTypes'
import UsagePermissionsForm from '@baserow/modules/core/components/settings/UsagePermissionsForm'
import { useVuelidate } from '@vuelidate/core'
import form from '@baserow/modules/core/mixins/form'
import { isSharedApplication } from '@baserow/modules/core/store/application'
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
    const enabled = this.$featureFlagIsEnabled('usage_permissions', {
      instanceOnly: true,
    })
    const permissionFields = enabled
      ? ['edit_permissions', 'usage_permissions']
      : []
    return {
      permissionFields,
      values: {
        name: '',
        ...Object.fromEntries(permissionFields.map((field) => [field, null])),
      },
      allowedValues: ['name', ...permissionFields],
    }
  },
  computed: {
    permissionScope() {
      if (isSharedApplication(this.application)) return {}
      return this.defaultValues.id
        ? { integration_id: this.defaultValues.id }
        : { application_id: this.application.id }
    },
    /** Shared integrations also require workspace-level management access. */
    canManageUsagePermissions() {
      return (
        this.permissionFields.length > 0 &&
        !this.hiddenFormFields.includes('usage_permissions') &&
        this.defaultValues.can_edit !== false &&
        (!isSharedApplication(this.application) ||
          this.$hasPermission(
            'workspace.create_integration',
            this.application.workspace,
            this.application.workspace.id
          ))
      )
    },
  },
  validations() {
    return {
      values: {
        edit_permissions: {
          keepAccess: helpers.withMessage(
            this.$t('usagePermissions.selfExclusionTitle'),
            (policy) =>
              !policy?.length ||
              this.application.workspace.permissions === 'ADMIN' ||
              // The server resolves indirect grants against current membership.
              policy.some(
                ({ subject_type: type, subject_id: id }) =>
                  type !== UserSubjectType.getType() ||
                  id === this.$store.getters['auth/getUserId']
              )
          ),
        },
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
