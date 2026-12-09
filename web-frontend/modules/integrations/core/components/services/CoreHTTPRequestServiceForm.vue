<template>
  <form @submit.prevent>
    <div class="row margin-bottom-2" style="--gap: 8px">
      <FormGroup
        small-label
        :label="
          application
            ? $t('coreHTTPRequestServiceForm.method')
            : $t('coreHTTPRequestServiceForm.httpMethod')
        "
        required
        :class="application ? 'col col-4' : 'col col-12'"
      >
        <Dropdown v-model="values.http_method">
          <DropdownItem
            v-for="method in methods"
            :key="method.value"
            :name="method.name"
            :value="method.value"
          >
          </DropdownItem>
        </Dropdown>
      </FormGroup>
      <FormGroup
        v-if="application"
        small-label
        :label="$t('coreHTTPRequestServiceForm.authentication')"
        class="col col-8"
      >
        <IntegrationDropdown
          :model-value="values.integration_id"
          :application="application"
          :integrations="integrations"
          :integration-type="integrationType"
          :allow-editing="editableFromHere"
          :none-label="$t('coreHTTPRequestServiceForm.noAuthentication')"
          :placeholder="$t('coreHTTPRequestServiceForm.noAuthentication')"
          @update:model-value="values.integration_id = $event"
        />
      </FormGroup>
    </div>
    <FormGroup
      class="margin-bottom-2"
      :label="$t('coreHTTPRequestServiceForm.url')"
      :required="!auth.integration"
      small-label
      :helper-text="
        auth.integration
          ? $t('coreHTTPRequestServiceForm.urlBaseHelper', {
              name: auth.integration.name,
            })
          : ''
      "
    >
      <div class="http-url-field">
        <HTTPBaseUrl
          v-if="auth.integration"
          :base-url="auth.integration.base_url"
        />
        <InjectedFormulaInput
          v-model="values.url"
          class="http-url-field__input"
          :placeholder="
            auth.integration
              ? $t('coreHTTPRequestServiceForm.urlPathPlaceholder')
              : $t('coreHTTPRequestServiceForm.urlPlaceholder')
          "
        />
      </div>
    </FormGroup>

    <FormGroup
      small-label
      :label="$t('coreHTTPRequestServiceForm.queryParams')"
      required
      class="margin-bottom-2"
    >
      <HTTPKeyValueList
        v-model="values.query_params"
        key-prefix="param"
        :locked-row="auth.query"
        :add-label="$t('coreHTTPRequestServiceForm.addQueryParam')"
      />
    </FormGroup>

    <FormGroup
      small-label
      :label="$t('coreHTTPRequestServiceForm.headers')"
      required
      class="margin-bottom-2"
    >
      <HTTPKeyValueList
        v-model="values.headers"
        key-prefix="header"
        :locked-row="auth.header"
        :add-label="$t('coreHTTPRequestServiceForm.addHeader')"
      />
      <HTTPAuthorizationHeaderWarning
        v-if="authorizationHeader"
        class="margin-top-2"
        :application="application"
        :url="values.url"
        :header="authorizationHeader"
        :integration-selected="Boolean(auth.integration)"
        @created="useHTTPAuth"
        @keep="authorizationHeaderKept = true"
      />
    </FormGroup>

    <FormGroup
      small-label
      :label="$t('coreHTTPRequestServiceForm.bodyType')"
      required
      class="margin-bottom-2"
    >
      <Dropdown v-model="values.body_type">
        <DropdownItem
          v-for="body_type in body_types"
          :key="body_type.value"
          :name="body_type.name"
          :value="body_type.value"
        >
        </DropdownItem>
      </Dropdown>
    </FormGroup>
    <FormGroup
      v-if="['json', 'raw'].includes(values.body_type)"
      class="margin-bottom-2"
      :label="$t('coreHTTPRequestServiceForm.bodyContent')"
      required
      small-label
    >
      <InjectedFormulaInput
        v-model="values.body_content"
        :placeholder="$t('coreHTTPRequestServiceForm.bodyPlaceholder')"
      />
    </FormGroup>
    <FormGroup
      v-if="['form'].includes(values.body_type)"
      class="margin-bottom-2"
      :label="$t('coreHTTPRequestServiceForm.formData')"
      required
      small-label
    >
      <HTTPKeyValueList
        v-model="values.form_data"
        key-prefix="form"
        :add-label="$t('coreHTTPRequestServiceForm.addFormData')"
      />
    </FormGroup>
    <FormGroup
      class="margin-bottom-2"
      small-label
      :label="$t('coreHTTPRequestServiceForm.timeout')"
      required
      :error-message="getFirstErrorMessage('timeout')"
    >
      <FormInput
        v-model="v$.values.timeout.$model"
        :placeholder="$t('coreHTTPRequestServiceForm.timeoutPlaceholder')"
        :to-value="(value) => parseInt(value)"
        type="number"
      >
        <template #suffix>{{
          $t('coreHTTPRequestServiceForm.seconds')
        }}</template>
      </FormInput>
    </FormGroup>
  </form>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import HTTPKeyValueList from '@baserow/modules/integrations/core/components/services/HTTPKeyValueList'
import HTTPAuthorizationHeaderWarning from '@baserow/modules/integrations/core/components/services/HTTPAuthorizationHeaderWarning'
import { HTTPAuthIntegrationType } from '@baserow/modules/integrations/core/integrationTypes'
import HTTPBaseUrl from '@baserow/modules/integrations/core/components/services/HTTPBaseUrl'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import {
  getHTTPAuthIntegrations,
  getHTTPAuthRows,
  getURLRelativeToBaseUrl,
  isAuthorizationHeader,
} from '@baserow/modules/integrations/core/utils/httpAuth'
import { useVuelidate } from '@vuelidate/core'
import {
  required,
  integer,
  minValue,
  maxValue,
  helpers,
} from '@vuelidate/validators'

export default {
  name: 'CoreHTTPRequestService',
  components: {
    InjectedFormulaInput,
    HTTPKeyValueList,
    HTTPBaseUrl,
    IntegrationDropdown,
    HTTPAuthorizationHeaderWarning,
  },
  mixins: [form],
  props: {
    /**
     * The application of the request, whose HTTP authentications it can use.
     */
    application: {
      type: Object,
      required: false,
      default: null,
    },
    // Hosts without an integrations page can offer editing in the dropdown.
    allowIntegrationEditing: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  setup() {
    return { v$: useVuelidate() }
  },
  data() {
    return {
      allowedValues: [
        'integration_id',
        'url',
        'http_method',
        'timeout',
        'body_type',
        'body_content',
        'query_params',
        'headers',
        'form_data',
      ],
      values: {
        integration_id: null,
        url: {},
        http_method: 'GET',
        timeout: 60,
        body_type: 'none',
        body_content: {},
        query_params: [],
        headers: [],
        form_data: [],
      },
      // Whether the warning about the `Authorization` header was dismissed.
      // Only while the form is open: it's shown again when it's opened again.
      authorizationHeaderKept: false,
    }
  },
  computed: {
    integrationType() {
      return this.$registry.get(
        'integration',
        HTTPAuthIntegrationType.getType()
      )
    },
    integrations() {
      return getHTTPAuthIntegrations(this.$store, this.application)
    },
    /**
     * The integration chosen, and the locked rows showing where its key goes.
     */
    auth() {
      return getHTTPAuthRows(this, this.application, this.values.integration_id)
    },
    /**
     * The `Authorization` header row to warn about, as anyone who can edit the
     * application can read it, unless the warning was dismissed.
     */
    authorizationHeader() {
      if (!this.application || this.authorizationHeaderKept) {
        return null
      }
      return this.values.headers.find(isAuthorizationHeader) || null
    },
    /**
     * A database has no integration settings page, so its integrations are
     * edited from here.
     */
    editableFromHere() {
      return (
        this.allowIntegrationEditing || this.application?.type === 'database'
      )
    },
    methods() {
      return [
        { name: 'GET', value: 'GET' },
        { name: 'POST', value: 'POST' },
        { name: 'PUT', value: 'PUT' },
        { name: 'DELETE', value: 'DELETE' },
        { name: 'PATCH', value: 'PATCH' },
        { name: 'HEAD', value: 'HEAD' },
        { name: 'OPTIONS', value: 'OPTIONS' },
      ]
    },
    body_types() {
      return [
        { name: 'None', value: 'none' },
        { name: 'JSON', value: 'json' },
        { name: 'Form multipart', value: 'form' },
        { name: 'Raw', value: 'raw' },
      ]
    },
  },
  methods: {
    /**
     * Uses the HTTP authentication created from the `Authorization` header
     * instead of it, with the URL now relative to its base URL.
     *
     * @param {object} integration The new HTTP authentication.
     */
    useHTTPAuth(integration) {
      this.values.integration_id = integration.id
      this.values.headers = this.values.headers.filter(
        (row) => !isAuthorizationHeader(row)
      )
      this.values.url = getURLRelativeToBaseUrl(
        this.values.url,
        integration.base_url
      )
    },
  },
  validations() {
    return {
      values: {
        timeout: {
          minValue: helpers.withMessage(
            this.$t('error.minValueField', { min: 1 }),
            minValue(1)
          ),
          maxValue: helpers.withMessage(
            this.$t('error.maxValueField', { max: 120 }),
            maxValue(120)
          ),
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            required
          ),
          integer: helpers.withMessage(this.$t('error.integerField'), integer),
        },
      },
    }
  },
}
</script>
