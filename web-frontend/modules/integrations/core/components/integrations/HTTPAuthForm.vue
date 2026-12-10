<template>
  <div>
    <FormGroup
      :label="$t('httpAuthForm.baseUrl')"
      required
      small-label
      class="margin-bottom-2"
      :helper-text="$t('httpAuthForm.baseUrlHelper')"
      :error-message="getFirstErrorMessage('base_url')"
    >
      <FormInput
        v-model="v$.values.base_url.$model"
        :placeholder="$t('httpAuthForm.baseUrlPlaceholder')"
        @blur="v$.values.base_url.$touch()"
      />
    </FormGroup>

    <FormGroup
      :label="$t('httpAuthForm.authType')"
      required
      small-label
      class="margin-bottom-2"
    >
      <div class="http-auth-form__types">
        <RadioCard
          v-for="option in authTypeOptions"
          :key="option.value"
          :value="option.value"
          :model-value="values.auth_type"
          :label="option.name"
          @update:model-value="v$.values.auth_type.$model = $event"
        >
          {{ option.description }}
        </RadioCard>
      </div>
    </FormGroup>

    <Alert
      v-if="hasKey && targetChanged"
      type="warning"
      class="margin-bottom-1"
    >
      {{ $t('httpAuthForm.keyRequiredAgain') }}
    </Alert>

    <FormGroup
      v-if="values.auth_type === 'basic'"
      :label="$t('httpAuthForm.keyIs')"
      small-label
      required
      class="margin-bottom-2"
    >
      <RadioGroup
        :model-value="values.key_as_username"
        :options="keyIsOptions"
        @update:model-value="values.key_as_username = $event"
      />
    </FormGroup>

    <div class="http-auth-form__credentials" :class="credentialsClass">
      <FormGroup
        v-if="values.auth_type === 'bearer'"
        :label="$t('httpAuthForm.scheme')"
        small-label
        required
      >
        <Dropdown
          :model-value="schemeChoice"
          :show-search="false"
          fixed-items
          @update:model-value="schemeChoice = $event"
        >
          <DropdownItem
            v-for="option in schemeOptions"
            :key="option.value"
            :name="option.name"
            :value="option.value"
            :description="option.description"
          />
        </Dropdown>
      </FormGroup>
      <FormGroup
        v-if="values.auth_type === 'bearer' && schemeChoice === 'other'"
        :label="$t('httpAuthForm.customScheme')"
        small-label
        required
        :error-message="getFirstErrorMessage('scheme')"
      >
        <FormInput
          v-model="v$.values.scheme.$model"
          class="http-auth-form__mono"
          :placeholder="$t('httpAuthForm.customSchemePlaceholder')"
          @blur="v$.values.scheme.$touch()"
        />
      </FormGroup>
      <FormGroup
        v-if="needsKeyName"
        :label="
          values.auth_type === 'query'
            ? $t('httpAuthForm.queryParamName')
            : $t('httpAuthForm.headerName')
        "
        small-label
        required
        :error-message="getFirstErrorMessage('key_name')"
      >
        <FormInput
          v-model="v$.values.key_name.$model"
          class="http-auth-form__mono"
          :placeholder="
            values.auth_type === 'query'
              ? $t('httpAuthForm.queryParamNamePlaceholder')
              : $t('httpAuthForm.headerNamePlaceholder')
          "
          @blur="v$.values.key_name.$touch()"
        />
      </FormGroup>
      <FormGroup
        v-if="values.auth_type === 'basic' && !values.key_as_username"
        :label="$t('httpAuthForm.username')"
        small-label
      >
        <FormInput
          v-model="values.username"
          :placeholder="$t('httpAuthForm.username')"
        />
      </FormGroup>
      <FormGroup
        :label="keyLabel"
        small-label
        required
        :error-message="getFirstErrorMessage('key')"
      >
        <div v-if="keyIsKept" class="http-auth-form__saved-key">
          <i class="iconoir-lock http-auth-form__saved-key-icon"></i>
          <span class="http-auth-form__saved-key-text">
            <strong>{{ $t('httpAuthForm.keySaved') }}</strong>
            · {{ $t('httpAuthForm.keySavedHint') }}
          </span>
          <Button type="secondary" size="small" @click="replacing = true">
            {{ $t('httpAuthForm.replaceKey') }}
          </Button>
        </div>
        <FormInput
          v-else
          v-model="v$.values.key.$model"
          type="password"
          autocomplete="new-password"
          :placeholder="
            values.auth_type === 'basic' && !values.key_as_username
              ? $t('httpAuthForm.password')
              : $t('httpAuthForm.keyPlaceholder')
          "
          @blur="v$.values.key.$touch()"
        />
      </FormGroup>
      <FormGroup
        v-if="values.auth_type === 'basic' && values.key_as_username"
        :label="$t('httpAuthForm.password')"
        small-label
      >
        <FormInput
          v-model="values.basic_password"
          :placeholder="$t('httpAuthForm.basicPasswordPlaceholder')"
        />
      </FormGroup>
    </div>
    <ButtonText
      v-if="replacing && !targetChanged"
      size="small"
      class="margin-top-1"
      @click="keepSavedKey"
    >
      {{ $t('httpAuthForm.keepSavedKey') }}
    </ButtonText>

    <div class="http-auth-form__preview margin-top-2">
      <span class="http-auth-form__preview-label">{{
        $t('httpAuthForm.sends')
      }}</span>
      <code class="http-auth-form__preview-value">{{ preview }}</code>
    </div>
    <p class="http-auth-form__note">
      <i class="iconoir-lock"></i>
      {{ $t('httpAuthForm.keyHelper') }}
    </p>
  </div>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import { helpers, required, requiredIf } from '@vuelidate/validators'
import { useVuelidate } from '@vuelidate/core'

// The characters a header name may contain.
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/

/**
 * Edits an HTTP authentication integration. The key is write-only: once saved
 * it is never shown again, and it has to be entered again when where it's sent
 * changes.
 */
export default {
  name: 'HTTPAuthForm',
  mixins: [form],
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
        base_url: '',
        auth_type: 'bearer',
        scheme: 'Bearer',
        key_name: '',
        username: '',
        key_as_username: false,
        basic_password: '',
        // Untouched (`null`) is dropped on submit to keep the stored key.
        key: null,
      },
      // Whether the person chose to replace a saved key.
      replacing: false,
      // Whether "Other…" was chosen as the scheme, so its word is typed.
      otherScheme: false,
      allowedValues: [
        'base_url',
        'auth_type',
        'scheme',
        'key_name',
        'username',
        'key_as_username',
        'basic_password',
        'key',
      ],
    }
  },
  computed: {
    authTypeOptions() {
      return [
        {
          value: 'bearer',
          name: this.$t('httpAuthForm.authTypeBearer'),
          description: this.$t('httpAuthForm.authTypeBearerDescription'),
        },
        {
          value: 'header',
          name: this.$t('httpAuthForm.authTypeHeader'),
          description: this.$t('httpAuthForm.authTypeHeaderDescription'),
        },
        {
          value: 'query',
          name: this.$t('httpAuthForm.authTypeQuery'),
          description: this.$t('httpAuthForm.authTypeQueryDescription'),
        },
        {
          value: 'basic',
          name: this.$t('httpAuthForm.authTypeBasic'),
          description: this.$t('httpAuthForm.authTypeBasicDescription'),
        },
      ]
    },
    /**
     * The schemes offered in the dropdown, and "Other…" for any other word.
     */
    schemeOptions() {
      return [
        {
          value: 'bearer',
          name: 'Bearer',
          description: this.$t('httpAuthForm.schemeBearerDescription'),
        },
        {
          value: 'token',
          name: 'Token',
          description: this.$t('httpAuthForm.schemeTokenDescription'),
        },
        {
          value: 'none',
          name: this.$t('httpAuthForm.schemeNone'),
          description: this.$t('httpAuthForm.schemeNoneDescription'),
        },
        {
          value: 'other',
          name: this.$t('httpAuthForm.schemeOther'),
          description: this.$t('httpAuthForm.schemeOtherDescription'),
        },
      ]
    },
    /**
     * The dropdown's choice for the scheme. A saved scheme that isn't one of
     * the listed ones is "Other…", with its word in the field next to it.
     */
    schemeChoice: {
      get() {
        if (this.otherScheme) {
          return 'other'
        }
        const preset = { Bearer: 'bearer', Token: 'token', '': 'none' }
        return preset[this.values.scheme ?? ''] ?? 'other'
      },
      set(choice) {
        const words = { bearer: 'Bearer', token: 'Token', none: '' }
        this.otherScheme = choice === 'other'
        if (choice === 'other') {
          // The custom field starts empty rather than with a listed word.
          if (Object.values(words).includes(this.values.scheme ?? '')) {
            this.v$.values.scheme.$model = ''
            // Not an error before anything could be typed.
            this.v$.values.scheme.$reset()
          }
          return
        }
        this.v$.values.scheme.$model = words[choice]
      },
    },
    credentialsClass() {
      if (this.values.auth_type === 'bearer') {
        return this.schemeChoice === 'other'
          ? 'http-auth-form__credentials--three'
          : 'http-auth-form__credentials--scheme'
      }
      return this.values.auth_type === 'basic'
        ? 'http-auth-form__credentials--halves'
        : 'http-auth-form__credentials--named'
    },
    /**
     * What the request sends, the key masked.
     */
    preview() {
      const masked = '••••••••'
      // Until a name is typed, the placeholder's stands in for it.
      const name = (placeholderKey) =>
        this.values.key_name || this.$t(placeholderKey)
      switch (this.values.auth_type) {
        case 'header':
          return `${name('httpAuthForm.headerNamePlaceholder')}: ${masked}`
        case 'query':
          return `?${name('httpAuthForm.queryParamNamePlaceholder')}=${masked}`
        case 'basic': {
          if (this.values.key_as_username) {
            return `Authorization: Basic base64(${masked}:${this.values.basic_password || ''})`
          }
          const username = this.values.username || 'username'
          return `Authorization: Basic base64(${username}:${masked})`
        }
        default: {
          const scheme = (this.values.scheme || '').trim()
          return `Authorization: ${scheme ? `${scheme} ` : ''}${masked}`
        }
      }
    },
    keyIsOptions() {
      return [
        { label: this.$t('httpAuthForm.password'), value: false },
        { label: this.$t('httpAuthForm.username'), value: true },
      ]
    },
    needsKeyName() {
      return ['header', 'query'].includes(this.values.auth_type)
    },
    hasKey() {
      return this.defaultValues.has_key === true
    },
    /**
     * Whether a field that decides where the key is sent changed since the
     * form opened. The saved key can't follow it there.
     */
    targetChanged() {
      return ['base_url', 'auth_type', 'key_name'].some(
        (name) => (this.defaultValues[name] ?? '') !== (this.values[name] ?? '')
      )
    },
    /**
     * Whether the saved key stays as it is: it can't be shown, so the form
     * says it's saved instead of showing an empty field.
     */
    keyIsKept() {
      return this.hasKey && !this.targetChanged && !this.replacing
    },
    keyLabel() {
      if (this.values.auth_type === 'basic') {
        return this.values.key_as_username
          ? this.$t('httpAuthForm.username')
          : this.$t('httpAuthForm.password')
      }
      return this.$t('httpAuthForm.keyLabel')
    },
  },
  methods: {
    keepSavedKey() {
      this.replacing = false
      this.v$.values.key.$model = null
    },
    getFormValues(deep = false) {
      const values = Object.assign(
        {},
        this.values,
        this.getChildFormsValues(deep)
      )
      if (values.key === null || (values.key === '' && this.keyIsKept)) {
        delete values.key
      }
      return values
    },
  },
  validations() {
    return {
      values: {
        base_url: {
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            required
          ),
          url: helpers.withMessage(
            this.$t('httpAuthForm.baseUrlInvalid'),
            (value) => !value || /^https?:\/\/[^/?#\s]+[^?#\s]*$/i.test(value)
          ),
        },
        auth_type: {},
        scheme: {
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            requiredIf(
              () =>
                this.values.auth_type === 'bearer' &&
                this.schemeChoice === 'other'
            )
          ),
          word: helpers.withMessage(
            this.$t('httpAuthForm.schemeInvalid'),
            (value) => !value || HEADER_NAME.test(value)
          ),
        },
        key_name: {
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            requiredIf(() => this.needsKeyName)
          ),
          headerName: helpers.withMessage(
            this.$t('httpAuthForm.headerNameInvalid'),
            (value) =>
              this.values.auth_type !== 'header' ||
              !value ||
              HEADER_NAME.test(value)
          ),
        },
        username: {},
        key: {
          required: helpers.withMessage(
            this.$t('error.requiredField'),
            requiredIf(() => !this.keyIsKept)
          ),
          // Basic auth separates the username from the password with a colon.
          noColon: helpers.withMessage(
            this.$t('httpAuthForm.keyColonInvalid'),
            (value) =>
              !(
                this.values.auth_type === 'basic' &&
                this.values.key_as_username &&
                (value || '').includes(':')
              )
          ),
        },
      },
    }
  },
}
</script>
