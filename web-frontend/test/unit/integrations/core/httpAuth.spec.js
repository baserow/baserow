import flushPromises from 'flush-promises'

import HTTPAuthForm from '@baserow/modules/integrations/core/components/integrations/HTTPAuthForm'
import HTTPKeyValueList from '@baserow/modules/integrations/core/components/services/HTTPKeyValueList'
import { HTTPAuthIntegrationType } from '@baserow/modules/integrations/core/integrationTypes'
import { getHTTPAuthRows } from '@baserow/modules/integrations/core/utils/httpAuth'
import { TestApp } from '@baserow/test/helpers/testApp'

const app = { $i18n: { t: (key) => key } }

describe('HTTPAuthIntegrationType', () => {
  const type = new HTTPAuthIntegrationType({ app })

  test.each([
    [
      { auth_type: 'bearer' },
      { in: 'header', name: 'Authorization', prefix: 'Bearer' },
    ],
    [
      { auth_type: 'bearer', scheme: 'Token' },
      { in: 'header', name: 'Authorization', prefix: 'Token' },
    ],
    [
      { auth_type: 'bearer', scheme: '' },
      { in: 'header', name: 'Authorization', prefix: '' },
    ],
    [
      { auth_type: 'basic' },
      { in: 'header', name: 'Authorization', prefix: 'Basic' },
    ],
    [
      { auth_type: 'header', key_name: 'X-API-Key' },
      { in: 'header', name: 'X-API-Key', prefix: '' },
    ],
    [
      { auth_type: 'query', key_name: 'api_key' },
      { in: 'query', name: 'api_key', prefix: '' },
    ],
  ])('says where the key of %o goes', (integration, expected) => {
    expect(type.getPlacement(integration)).toMatchObject(expected)
  })

  test('is in error without a base URL or a saved key', () => {
    expect(type.getErrorMessage({ base_url: '', has_key: true })).toBe(
      'httpAuthIntegrationType.errorNoBaseUrl'
    )
    expect(
      type.getErrorMessage({ base_url: 'https://a.test', has_key: false })
    ).toBe('httpAuthIntegrationType.errorNoKey')
    expect(
      type.getErrorMessage({ base_url: 'https://a.test', has_key: true })
    ).toBe(null)
  })
})

describe('getHTTPAuthRows', () => {
  const integration = {
    id: 7,
    type: 'http_auth',
    name: 'My API',
    base_url: 'https://api.example.com',
    auth_type: 'query',
    key_name: 'api_key',
  }
  const context = {
    $store: {
      getters: {
        'integration/getIntegrationById': (application, id) =>
          id === 7 ? integration : null,
      },
    },
    $registry: { get: () => new HTTPAuthIntegrationType({ app }) },
  }

  test('adds a locked query parameter row, without the key', () => {
    const rows = getHTTPAuthRows(context, { id: 1 }, 7)

    expect(rows.integration).toBe(integration)
    expect(rows.header).toBe(null)
    expect(rows.query).toEqual({
      name: 'api_key',
      prefix: '',
      source: 'My API',
      label: 'httpAuthForm.keyLabel',
    })
  })

  test('adds nothing without an integration', () => {
    expect(getHTTPAuthRows(context, { id: 1 }, null)).toEqual({
      integration: null,
      header: null,
      query: null,
    })
  })
})

describe('HTTPAuthForm', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const saved = {
    base_url: 'https://api.example.com/v1',
    auth_type: 'bearer',
    key_name: '',
    username: '',
    has_key: true,
  }

  async function mountComponent(defaultValues = {}) {
    return await testApp.mount(HTTPAuthForm, {
      props: { application: { id: 1 }, defaultValues },
    })
  }

  test('shows a saved key as saved, and keeps it', async () => {
    const wrapper = await mountComponent(saved)

    expect(wrapper.find('.http-auth-form__saved-key').exists()).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.vm.getFormValues()).not.toHaveProperty('key')
    expect(wrapper.vm.isFormValid()).toBe(true)
  })

  test('asks for a new key on Replace, until the saved one is kept', async () => {
    const wrapper = await mountComponent(saved)

    await wrapper.find('.http-auth-form__saved-key button').trigger('click')
    await flushPromises()

    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.vm.isFormValid()).toBe(false)

    wrapper.vm.keepSavedKey()
    await flushPromises()

    expect(wrapper.find('.http-auth-form__saved-key').exists()).toBe(true)
    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(wrapper.vm.getFormValues()).not.toHaveProperty('key')
  })

  test('picks the scheme of an Authorization header from a list', async () => {
    const wrapper = await mountComponent()
    const dropdown = () => wrapper.findComponent({ name: 'Dropdown' })

    expect(dropdown().exists()).toBe(true)
    expect(wrapper.vm.schemeChoice).toBe('bearer')
    expect(wrapper.vm.preview).toBe('Authorization: Bearer ••••••••')

    wrapper.vm.schemeChoice = 'token'
    await flushPromises()
    expect(wrapper.vm.getFormValues().scheme).toBe('Token')

    wrapper.vm.schemeChoice = 'none'
    await flushPromises()
    expect(wrapper.vm.getFormValues().scheme).toBe('')
    expect(wrapper.vm.preview).toBe('Authorization: ••••••••')

    wrapper.vm.v$.values.auth_type.$model = 'header'
    await flushPromises()
    expect(dropdown().exists()).toBe(false)
  })

  test('asks for the word of another scheme', async () => {
    const wrapper = await mountComponent()
    wrapper.vm.v$.values.base_url.$model = 'https://api.example.com'
    wrapper.vm.v$.values.key.$model = 'secret'

    wrapper.vm.schemeChoice = 'other'
    await flushPromises()
    // The custom field starts empty and must be filled in.
    expect(wrapper.vm.values.scheme).toBe('')
    expect(wrapper.vm.isFormValid()).toBe(false)

    wrapper.vm.v$.values.scheme.$model = 'SSWS'
    await flushPromises()
    expect(wrapper.vm.schemeChoice).toBe('other')
    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(wrapper.vm.preview).toBe('Authorization: SSWS ••••••••')
  })

  test('opens a saved scheme that is not listed on Other', async () => {
    const wrapper = await mountComponent({ ...saved, scheme: 'ApiKey' })

    expect(wrapper.vm.schemeChoice).toBe('other')
    expect(wrapper.vm.values.scheme).toBe('ApiKey')
  })

  test('sends the key as the username when the API expects it', async () => {
    const wrapper = await mountComponent()
    wrapper.vm.v$.values.base_url.$model = 'https://api.stripe.com'
    wrapper.vm.v$.values.auth_type.$model = 'basic'
    await flushPromises()
    expect(wrapper.vm.preview).toBe(
      'Authorization: Basic base64(username:••••••••)'
    )

    wrapper
      .findComponent({ name: 'RadioGroup' })
      .vm.$emit('update:modelValue', true)
    await flushPromises()

    expect(wrapper.vm.values.key_as_username).toBe(true)
    expect(wrapper.vm.preview).toBe('Authorization: Basic base64(••••••••:)')
    wrapper.vm.v$.values.key.$model = 'sk:test'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(false)
    wrapper.vm.v$.values.key.$model = 'sk_test'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(wrapper.vm.getFormValues()).toMatchObject({
      key_as_username: true,
      key: 'sk_test',
    })
  })

  test('previews where the key goes for each type', async () => {
    const wrapper = await mountComponent()

    wrapper.vm.v$.values.auth_type.$model = 'header'
    wrapper.vm.v$.values.key_name.$model = 'X-API-Key'
    await flushPromises()
    expect(wrapper.vm.preview).toBe('X-API-Key: ••••••••')

    wrapper.vm.v$.values.auth_type.$model = 'query'
    await flushPromises()
    expect(wrapper.vm.preview).toBe('?X-API-Key=••••••••')
  })

  test('refuses a scheme of more than one word', async () => {
    const wrapper = await mountComponent()

    wrapper.vm.v$.values.base_url.$model = 'https://api.example.com'
    wrapper.vm.v$.values.key.$model = 'secret'
    wrapper.vm.v$.values.scheme.$model = 'Token key'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(false)

    wrapper.vm.v$.values.scheme.$model = 'Token'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(wrapper.vm.getFormValues().scheme).toBe('Token')
  })

  test('picks how the key is sent from the cards', async () => {
    const wrapper = await mountComponent()

    const cards = wrapper.findAllComponents({ name: 'RadioCard' })
    expect(cards.map((card) => card.props('value'))).toEqual([
      'bearer',
      'header',
      'query',
      'basic',
    ])
    await cards[2].trigger('click')
    await flushPromises()

    expect(wrapper.vm.values.auth_type).toBe('query')
  })

  test('asks for the key again when the base URL changes', async () => {
    const wrapper = await mountComponent(saved)

    wrapper.vm.v$.values.base_url.$model = 'https://other.example.com'
    await flushPromises()

    expect(wrapper.find('.alert--warning').exists()).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.vm.isFormValid()).toBe(false)
    wrapper.vm.v$.values.key.$model = 'new-key'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(wrapper.vm.getFormValues().key).toBe('new-key')
  })

  test('needs a key and a header name for a new custom header', async () => {
    const wrapper = await mountComponent()

    wrapper.vm.v$.values.base_url.$model = 'https://api.example.com'
    wrapper.vm.v$.values.auth_type.$model = 'header'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(false)

    wrapper.vm.v$.values.key_name.$model = 'X-API-Key'
    wrapper.vm.v$.values.key.$model = 'secret'
    await flushPromises()
    expect(wrapper.vm.isFormValid()).toBe(true)
  })

  test('refuses a base URL with a query string', async () => {
    const wrapper = await mountComponent()

    wrapper.vm.v$.values.base_url.$model = 'https://api.example.com?key=1'
    wrapper.vm.v$.values.key.$model = 'secret'
    await flushPromises()

    expect(wrapper.vm.isFormValid()).toBe(false)
  })
})

describe('HTTPKeyValueList', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('shows a locked row with where the key goes, never the key', async () => {
    const wrapper = await testApp.mount(HTTPKeyValueList, {
      props: {
        keyPrefix: 'header',
        addLabel: 'add header',
        modelValue: [],
        lockedRow: {
          name: 'Authorization',
          prefix: 'Bearer',
          source: 'My API',
          label: 'Token',
        },
      },
    })

    const row = wrapper.find('.http-key-value-list__locked-row')
    expect(row.exists()).toBe(true)
    // A header like the others, disabled, that never shows the key.
    expect(row.find('input').element.value).toBe('Authorization')
    expect(row.find('input').attributes('disabled')).toBeDefined()
    const value = row.find('.http-key-value-list__locked-value')
    expect(value.classes()).toContain('form-input--disabled')
    expect(value.find('.http-key-value-list__locked-prefix').text()).toBe(
      'Bearer'
    )
    expect(value.find('.get-formula-component__source-name').text()).toBe(
      'My API'
    )
    expect(value.find('.get-formula-component__leaf').text()).toBe('Token')
  })
})
