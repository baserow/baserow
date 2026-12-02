import { TestApp } from '@baserow/test/helpers/testApp'
import PasswordRegister from '@baserow/modules/core/components/auth/PasswordRegister'
import Signup from '@baserow/modules/core/pages/signup.vue'

describe('Signup page', () => {
  let testApp = null
  let push = null

  beforeEach(async () => {
    testApp = new TestApp()
    testApp.mock.onGet('/settings/').reply(200, { allow_new_signups: true })
    testApp.mock
      .onGet('/auth-provider/login-options/')
      .reply(200, { password: { type: 'password' } })
    await testApp.store.dispatch('authProvider/fetchLoginOptions')
  })

  afterEach(async () => {
    push?.mockRestore()
    await testApp.afterEach()
  })

  test.each([
    [
      'original=%2Ftemplate%2Fx%2Fprivate-link%2Fabc',
      '/template/x/private-link/abc',
    ],
    ['original=https%3A%2F%2Fe.com', { name: 'all-workspaces' }],
    ['original=%2F%2Fe.com', { name: 'all-workspaces' }],
    ['original=%2Fa&original=%2Fb', { name: 'all-workspaces' }],
  ])('follows only a single relative original: %s', async (query, expected) => {
    const wrapper = await testApp.mount(Signup, { route: `/signup?${query}` })
    push = vi.spyOn(testApp.nuxtApp.$router, 'push').mockResolvedValue()

    wrapper.findComponent(PasswordRegister).vm.$emit('success', {})

    expect(push).toHaveBeenCalledWith(expected)
  })
})
