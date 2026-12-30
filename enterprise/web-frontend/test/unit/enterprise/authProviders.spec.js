import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import AuthProviders from '@baserow_enterprise/pages/admin/authProviders'

describe('Admin authentication providers', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('names each switch and locks the last enabled provider', async () => {
    testApp.mock.onGet('/admin/auth-provider/').reply(200, {
      auth_provider_types: [
        {
          type: 'password',
          auth_providers: [{ id: 1, type: 'password', enabled: true }],
        },
        {
          type: 'google',
          auth_providers: [
            { id: 2, type: 'google', name: 'Company SSO', enabled: true },
          ],
        },
      ],
    })
    testApp.mock
      .onGet('/admin/auth-provider/next-id/')
      .reply(200, { next_provider_id: 3 })
    testApp.mock.onPatch('/admin/auth-provider/2/').reply(200, {})

    const wrapper = await testApp.mount(AuthProviders)
    const [password, google] = wrapper.findAll('button[role="switch"]')
    expect(password.element.labels[0].textContent.trim()).toBe(
      'authProviderTypes.password'
    )
    expect(google.element.labels[0].textContent.trim()).toBe('Company SSO')
    expect(google.attributes('aria-checked')).toBe('true')

    google.element.labels[0].click()
    await flushPromises()
    expect(testApp.mock.history.patch).toHaveLength(1)
    expect(JSON.parse(testApp.mock.history.patch[0].data)).toEqual({
      enabled: false,
    })
    expect(google.attributes('aria-checked')).toBe('false')
    expect(password.attributes('aria-checked')).toBe('true')
    expect(password.attributes('aria-disabled')).toBe('true')
    expect(password.attributes('tabindex')).toBe('-1')

    await password.trigger('click')
    expect(testApp.mock.history.patch).toHaveLength(1)

    await google.trigger('click')
    await flushPromises()
    expect(testApp.mock.history.patch).toHaveLength(2)
    expect(password.attributes('aria-disabled')).toBeUndefined()
    expect(password.attributes('tabindex')).toBeUndefined()
  })
})
