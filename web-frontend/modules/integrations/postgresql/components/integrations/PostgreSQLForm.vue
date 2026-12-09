<template>
  <div class="postgresql-form">
    <div class="postgresql-form__section">
      <h3 class="postgresql-form__section-title">
        {{ $t('postgresqlForm.server') }}
      </h3>
      <div class="postgresql-form__row">
        <FormGroup
          :label="$t('postgresqlForm.host')"
          required
          small-label
          class="postgresql-form__field"
          :error-message="getFirstErrorMessage('host')"
        >
          <FormInput
            v-model="v$.values.host.$model"
            :placeholder="$t('postgresqlForm.hostPlaceholder')"
            @blur="v$.values.host.$touch()"
          />
        </FormGroup>
        <FormGroup
          :label="$t('postgresqlForm.port')"
          required
          small-label
          class="postgresql-form__field postgresql-form__field--narrow"
          :error-message="getFirstErrorMessage('port')"
        >
          <FormInput
            v-model="v$.values.port.$model"
            type="number"
            :to-value="(value) => parseInt(value)"
            @blur="v$.values.port.$touch()"
          />
        </FormGroup>
      </div>
      <div class="postgresql-form__row">
        <FormGroup
          :label="$t('postgresqlForm.database')"
          required
          small-label
          class="postgresql-form__field"
          :error-message="getFirstErrorMessage('database')"
        >
          <FormInput
            v-model="v$.values.database.$model"
            @blur="v$.values.database.$touch()"
          />
        </FormGroup>
        <FormGroup
          :label="$t('postgresqlForm.sslmode')"
          small-label
          class="postgresql-form__field postgresql-form__field--narrow"
        >
          <Dropdown
            v-model="values.sslmode"
            :show-search="false"
            class="postgresql-form__sslmode dropdown--floating-left"
          >
            <DropdownItem
              v-for="option in sslModeOptions"
              :key="option.value"
              :name="option.value"
              :value="option.value"
              :description="option.description"
            />
          </Dropdown>
        </FormGroup>
      </div>
    </div>

    <div class="postgresql-form__section">
      <h3 class="postgresql-form__section-title">
        {{ $t('postgresqlForm.signIn') }}
      </h3>
      <p class="postgresql-form__section-description">
        {{ $t('postgresqlForm.signInDescription') }}
      </p>
      <div class="postgresql-form__row">
        <FormGroup
          :label="$t('postgresqlForm.username')"
          required
          small-label
          class="postgresql-form__field"
          :error-message="getFirstErrorMessage('username')"
        >
          <FormInput
            v-model="v$.values.username.$model"
            @blur="v$.values.username.$touch()"
          />
        </FormGroup>
        <FormGroup
          :label="$t('postgresqlForm.password')"
          small-label
          class="postgresql-form__field"
        >
          <FormInput
            v-model="values.password"
            type="password"
            autocomplete="new-password"
            :placeholder="
              hasPassword ? $t('postgresqlForm.passwordKeepPlaceholder') : ''
            "
          />
        </FormGroup>
      </div>
    </div>

    <!-- Beside the modal's button when it offers a place, else below. -->
    <Teleport :to="footer" :disabled="!footer">
      <div class="postgresql-form__test">
        <Button
          type="secondary"
          size="large"
          :loading="testing"
          :disabled="testing"
          @click.prevent="testConnection"
        >
          {{ $t('postgresqlForm.testConnection') }}
        </Button>
        <span
          v-if="testResult"
          class="postgresql-form__test-status"
          :class="
            testResult.success
              ? 'postgresql-form__test-status--success'
              : 'postgresql-form__test-status--error'
          "
        >
          {{
            testResult.success
              ? $t('postgresqlForm.testConnected', {
                  version: testResult.serverVersion,
                })
              : testResult.error
          }}
        </span>
      </div>
    </Teleport>
  </div>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import { required, integer, minValue, maxValue } from '@vuelidate/validators'
import { useVuelidate } from '@vuelidate/core'
import PostgreSQLIntegrationService from '@baserow/modules/integrations/postgresql/services/postgresqlIntegration'
import { POSTGRESQL_SSL_MODES } from '@baserow/modules/integrations/core/enums'

const SSL_MODE_DESCRIPTIONS = {
  disable: 'postgresqlForm.sslmodeDisable',
  allow: 'postgresqlForm.sslmodeAllow',
  prefer: 'postgresqlForm.sslmodePrefer',
  require: 'postgresqlForm.sslmodeRequire',
  'verify-ca': 'postgresqlForm.sslmodeVerifyCa',
  'verify-full': 'postgresqlForm.sslmodeVerifyFull',
}

export default {
  name: 'PostgreSQLForm',
  mixins: [form],
  inject: {
    footer: { from: 'integrationModalFooter', default: null },
  },
  props: {
    application: {
      type: Object,
      required: true,
    },
  },
  setup() {
    return { v$: useVuelidate() }
  },
  data() {
    return {
      values: {
        host: '',
        port: 5432,
        database: '',
        username: '',
        // Blank is dropped on submit to keep the stored password, as the
        // connection test reads it.
        password: null,
        sslmode: 'prefer',
      },
      allowedValues: [
        'host',
        'port',
        'database',
        'username',
        'password',
        'sslmode',
      ],
      testing: false,
      testResult: null,
    }
  },
  computed: {
    hasPassword() {
      return this.defaultValues.has_password === true
    },
    isEdit() {
      return Boolean(this.defaultValues.id)
    },
    sslModeOptions() {
      return POSTGRESQL_SSL_MODES.map((value) => ({
        value,
        description: this.$t(SSL_MODE_DESCRIPTIONS[value]),
      }))
    },
  },
  watch: {
    // The result is about the settings that were tested.
    values: {
      handler() {
        this.testResult = null
      },
      deep: true,
    },
  },
  methods: {
    getFormValues(deep = false) {
      const values = Object.assign(
        {},
        this.values,
        this.getChildFormsValues(deep)
      )
      if (!values.password) {
        delete values.password
      }
      return values
    },
    /**
     * Tests the settings as they are in the form, saved or not. A blank
     * password is the saved one.
     */
    async testConnection() {
      this.v$.values.$touch()
      if (this.v$.values.$invalid) {
        return
      }
      const values = {
        host: this.values.host,
        port: this.values.port,
        database: this.values.database,
        username: this.values.username,
        password: this.values.password ?? '',
        sslmode: this.values.sslmode,
      }
      const service = PostgreSQLIntegrationService(this.$client)
      this.testing = true
      try {
        const { data } = this.isEdit
          ? await service.testConnection(this.defaultValues.id, values)
          : await service.testUnsavedConnection(this.application.id, values)
        this.testResult = {
          success: true,
          // "14.25 (Debian 14.25-1.pgdg12+1)" reads as "14.25".
          serverVersion: data.server_version.split(' ')[0],
        }
      } catch (error) {
        if (!error.handler) {
          throw error
        }
        error.handler.handled()
        this.testResult = {
          success: false,
          error: this.getTestError(error.handler),
        }
      } finally {
        this.testing = false
      }
    },
    getTestError(handler) {
      if (handler.code === 'ERROR_POSTGRESQL_CONNECTION_FAILED') {
        return handler.detail
      }
      if (handler.code === 'ERROR_INTEGRATION_CREDENTIAL_REQUIRED') {
        return this.$t('postgresqlForm.testPasswordRequired')
      }
      return this.$t('postgresqlForm.testFailed')
    },
  },
  validations() {
    return {
      values: {
        host: { required },
        port: {
          required,
          integer,
          minValue: minValue(1),
          maxValue: maxValue(65535),
        },
        database: { required },
        username: { required },
        password: {},
        sslmode: {},
      },
    }
  },
}
</script>
