import flushPromises from 'flush-promises'
import { computed, ref } from 'vue'

import CoreHTTPDataSourceServiceForm from '@baserow/modules/integrations/core/components/services/CoreHTTPDataSourceServiceForm'
import CoreHTTPRequestServiceForm from '@baserow/modules/integrations/core/components/services/CoreHTTPRequestServiceForm'
import HTTPAuthForm from '@baserow/modules/integrations/core/components/integrations/HTTPAuthForm'
import HTTPKeyValueList from '@baserow/modules/integrations/core/components/services/HTTPKeyValueList'
import HTTPAuthorizationHeaderWarning from '@baserow/modules/integrations/core/components/services/HTTPAuthorizationHeaderWarning'
import {
  getBaseUrlOfRequest,
  getFormulaPlainText,
  getHTTPAuthPrefillValues,
  getURLRelativeToBaseUrl,
  isAuthorizationHeader,
} from '@baserow/modules/integrations/core/utils/httpAuth'
import { TestApp } from '@baserow/test/helpers/testApp'

const simple = (formula) => ({ formula, mode: 'simple' })
const header = (value, key = 'Authorization') => ({
  id: `row-${key}`,
  key,
  value: simple(value),
})

describe('isAuthorizationHeader', () => {
  test.each([
    ['Authorization', true],
    ['authorization', true],
    [' AUTHORIZATION ', true],
    ['X-API-Key', false],
    ['', false],
  ])('%s is an Authorization header: %s', (key, expected) => {
    expect(isAuthorizationHeader({ key })).toBe(expected)
  })
})

describe('getFormulaPlainText', () => {
  test.each([
    [simple("'Bearer abc'"), 'Bearer abc'],
    [simple("'it\\'s'"), "it's"],
    [simple("concat('Bearer ', 'abc')"), 'Bearer abc'],
    [{ formula: 'raw text', mode: 'raw' }, 'raw text'],
    [simple(''), ''],
    [simple("concat('Bearer ', get('page_parameter.token'))"), null],
    [simple("get('page_parameter.token')"), null],
    [simple("upper('abc')"), null],
    [simple("'unclosed"), null],
  ])('reads %o as %o', (value, expected) => {
    expect(getFormulaPlainText(value)).toBe(expected)
  })
})

describe('getBaseUrlOfRequest', () => {
  test.each([
    ["'https://api.example.com/v1/users?page=2'", 'https://api.example.com'],
    ["'http://localhost:8000/api'", 'http://localhost:8000'],
    ["'HTTPS://API.Example.com'", 'https://api.example.com'],
    [
      "concat('https://api.example.com/users/', get('page_parameter.id'))",
      'https://api.example.com',
    ],
    ["get('data_source.url')", ''],
    ["'/users'", ''],
    ["'ftp://files.example.com'", ''],
  ])('takes the base URL of %s', (formula, expected) => {
    expect(getBaseUrlOfRequest(simple(formula))).toBe(expected)
  })
})

describe('getHTTPAuthPrefillValues', () => {
  const url = simple("'https://api.example.com/v1/users'")
  const base = { base_url: 'https://api.example.com', auth_type: 'bearer' }

  test.each([
    ["'Bearer sk-123'", { scheme: 'Bearer', key: 'sk-123' }],
    // The schemes the form lists keep its case.
    ["'bearer sk-123'", { scheme: 'Bearer', key: 'sk-123' }],
    ["'Token sk-123'", { scheme: 'Token', key: 'sk-123' }],
    ["'Basic dXNlcjpwYXNz'", { scheme: 'Basic', key: 'dXNlcjpwYXNz' }],
    // Without a first word, the value is the key alone.
    ["'sk-123'", { scheme: '', key: 'sk-123' }],
    ["'  Bearer   sk 123 '", { scheme: 'Bearer', key: 'sk 123' }],
  ])('makes an Authorization header of %s', (value, expected) => {
    expect(
      getHTTPAuthPrefillValues(url, header(value, 'authorization'))
    ).toEqual({ ...base, ...expected })
  })

  test.each([
    ["concat('Bearer ', get('page_parameter.token'))", 'Bearer'],
    ["concat('Token ', get('page_parameter.token'))", 'Token'],
    ["get('page_parameter.token')", ''],
  ])(
    'leaves the key out of %s, a value with a data reference',
    (value, scheme) => {
      expect(getHTTPAuthPrefillValues(url, header(value))).toEqual({
        ...base,
        scheme,
      })
    }
  )

  test('leaves an empty key out', () => {
    expect(getHTTPAuthPrefillValues(simple(''), header("'Bearer '"))).toEqual({
      base_url: '',
      auth_type: 'bearer',
      scheme: 'Bearer',
    })
  })

  test('keeps the default scheme of an empty value', () => {
    expect(getHTTPAuthPrefillValues(url, header("''"))).toEqual(base)
  })
})

describe('getURLRelativeToBaseUrl', () => {
  test.each([
    [
      "'https://api.example.com/v1/users'",
      'https://api.example.com',
      "'/v1/users'",
    ],
    [
      "'https://api.example.com/v1/users'",
      'https://api.example.com/v1',
      "'/users'",
    ],
    ["'https://api.example.com'", 'https://api.example.com/', "'/'"],
    ["'https://API.example.com?a=1'", 'https://api.example.com', "'?a=1'"],
    [
      "'HTTPS://API.example.com/v1/users'",
      'https://api.example.com/v1',
      "'/users'",
    ],
    // The path is compared as it is, like the request does.
    [
      "'https://api.example.com/v1/users'",
      'https://api.example.com/V1',
      "'https://api.example.com/v1/users'",
    ],
    [
      "concat('https://api.example.com/users/', get('page_parameter.id'))",
      'https://api.example.com',
      "concat('/users/', get('page_parameter.id'))",
    ],
    [
      "concat('https://api.example.com', get('page_parameter.path'))",
      'https://api.example.com',
      "concat('', get('page_parameter.path'))",
    ],
    // Not on the base URL: kept, for the request to refuse it.
    [
      "'https://other.example.com/users'",
      'https://api.example.com',
      "'https://other.example.com/users'",
    ],
    [
      "'https://api.example.com.evil.test/users'",
      'https://api.example.com',
      "'https://api.example.com.evil.test/users'",
    ],
    [
      "get('data_source.url')",
      'https://api.example.com',
      "get('data_source.url')",
    ],
  ])('makes %s relative to %s', (formula, baseUrl, expected) => {
    expect(getURLRelativeToBaseUrl(simple(formula), baseUrl)).toEqual(
      simple(expected)
    )
  })

  test('makes a raw URL relative', () => {
    expect(
      getURLRelativeToBaseUrl(
        { formula: 'https://api.example.com/users', mode: 'raw' },
        'https://api.example.com'
      )
    ).toEqual({ formula: '/users', mode: 'raw' })
  })
})

describe('Authorization header warning', () => {
  let testApp = null
  const application = { id: 1, type: 'builder', workspace: { id: 1 } }
  const integration = {
    id: 42,
    type: 'http_auth',
    name: 'My API',
    application_id: 1,
    base_url: 'https://api.example.com',
    auth_type: 'bearer',
    has_key: true,
  }

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const requestValues = (headers) => ({
    url: simple("'https://api.example.com/users'"),
    http_method: 'GET',
    headers,
    query_params: [],
    form_data: [],
    integration_id: null,
  })

  const mountRequestForm = (headers) =>
    testApp.mount(CoreHTTPRequestServiceForm, {
      props: { application, defaultValues: requestValues(headers) },
    })

  test('warns about an Authorization header in the request action', async () => {
    const wrapper = await mountRequestForm([header("'Bearer sk-123'")])

    expect(wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()).toBe(
      true
    )
  })

  test('warns when an Authorization header is added', async () => {
    const wrapper = await mountRequestForm([header("'json'", 'Accept')])
    expect(wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()).toBe(
      false
    )

    // The second list is the headers, after the query parameters.
    wrapper
      .findAllComponents(HTTPKeyValueList)[1]
      .vm.$emit('update:modelValue', [
        header("'json'", 'Accept'),
        header("'Bearer sk-123'", 'authorization'),
      ])
    await flushPromises()

    expect(wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()).toBe(
      true
    )
  })

  test('Keep as header dismisses the warning', async () => {
    const wrapper = await mountRequestForm([header("'Bearer sk-123'")])

    const buttons = wrapper
      .findComponent(HTTPAuthorizationHeaderWarning)
      .findAll('.alert__actions-button-text')
    await buttons[1].trigger('click')

    expect(wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()).toBe(
      false
    )
    expect(wrapper.vm.values.headers).toHaveLength(1)
  })

  test('opens a new HTTP authentication filled in from the request', async () => {
    const wrapper = await mountRequestForm([header("'Bearer sk-123'")])

    await wrapper
      .findComponent(HTTPAuthorizationHeaderWarning)
      .find('.alert__actions-button-text')
      .trigger('click')
    await flushPromises()

    await vi.dynamicImportSettled()
    await flushPromises()
    const form = wrapper.findComponent(HTTPAuthForm)
    expect(form.exists()).toBe(true)
    expect(form.vm.values).toMatchObject({
      base_url: 'https://api.example.com',
      auth_type: 'bearer',
      scheme: 'Bearer',
      key: 'sk-123',
    })
  })

  test('uses the new HTTP authentication instead of the header', async () => {
    const wrapper = await mountRequestForm([
      header("'json'", 'Accept'),
      header("'Bearer sk-123'"),
    ])

    wrapper
      .findComponent(HTTPAuthorizationHeaderWarning)
      .vm.$emit('created', integration)
    await flushPromises()

    expect(wrapper.vm.values.integration_id).toBe(42)
    expect(wrapper.vm.values.headers.map(({ key }) => key)).toEqual(['Accept'])
    expect(wrapper.vm.values.url).toEqual(simple("'/users'"))
    expect(wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()).toBe(
      false
    )
  })

  test('offers no other HTTP authentication when one is selected', async () => {
    const selected = { ...integration, id: 7, name: 'Selected API' }
    const wrapper = await testApp.mount(CoreHTTPRequestServiceForm, {
      props: {
        application: { ...application, integrations: [selected] },
        defaultValues: {
          ...requestValues([header("'Bearer sk-123'")]),
          url: simple("'/users'"),
          integration_id: 7,
        },
      },
    })

    const warning = wrapper.findComponent(HTTPAuthorizationHeaderWarning)
    expect(warning.exists()).toBe(true)
    expect(warning.text()).toContain(
      'httpAuthorizationHeaderWarning.descriptionWithIntegration'
    )
    expect(warning.findAll('.alert__actions-button-text')).toHaveLength(1)
    expect(warning.text()).not.toContain(
      'httpAuthorizationHeaderWarning.useHTTPAuthentication'
    )
    expect(wrapper.findComponent(HTTPAuthForm).exists()).toBe(false)
  })

  describe('in the HTTP data source', () => {
    const mountDataSourceForm = (headers, integrationId) =>
      testApp.mount(CoreHTTPDataSourceServiceForm, {
        props: {
          application,
          service: { id: 1, type: 'http_data_source', integration_id: null },
          defaultValues: {
            url: simple("'https://api.example.com/users'"),
            headers,
            query_params: [],
            timeout: 30,
            returns_list: false,
          },
        },
        global: {
          provide: {
            dataSourceIntegrationId: computed({
              get: () => integrationId.value,
              set: (value) => {
                integrationId.value = value
              },
            }),
          },
        },
      })

    test('marks the Headers tab and warns on top of it', async () => {
      const integrationId = ref(null)
      const wrapper = await mountDataSourceForm(
        [header("'Bearer sk-123'")],
        integrationId
      )

      expect(wrapper.html()).toContain('iconoir-warning-triangle')
      wrapper.vm.selectedTab = 1
      await flushPromises()
      expect(
        wrapper.findComponent(HTTPAuthorizationHeaderWarning).exists()
      ).toBe(true)
    })

    test('selects the new HTTP authentication in the data source form', async () => {
      const integrationId = ref(null)
      const wrapper = await mountDataSourceForm(
        [header("'Bearer sk-123'")],
        integrationId
      )
      wrapper.vm.selectedTab = 1
      await flushPromises()

      wrapper
        .findComponent(HTTPAuthorizationHeaderWarning)
        .vm.$emit('created', integration)
      await flushPromises()

      expect(integrationId.value).toBe(42)
      expect(wrapper.vm.values.headers).toEqual([])
      expect(wrapper.vm.values.url).toEqual(simple("'/users'"))
      expect(wrapper.html()).not.toContain('iconoir-warning-triangle')
    })
  })
})
