import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { TestApp } from '@baserow/test/helpers/testApp'

describe('template page', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  it.each([
    [
      'signed in',
      { completed_onboarding: true },
      'all-workspaces',
      { template: 'crm' },
    ],
    [
      'signed in before the onboarding',
      { completed_onboarding: false },
      'template',
      {},
    ],
    ['anonymous', null, 'template', {}],
  ])(
    'a template link opened %s lands on %s',
    async (_title, user, name, query) => {
      if (user) {
        testApp.authenticate({ id: 1, ...user })
      }
      testApp.mock
        .onGet('/settings/')
        .reply(200, { allow_user_templates: true })
      testApp.mock.onGet('/workspaces/').reply(200, [])
      testApp.mock.onGet('/applications/').reply(200, [])
      testApp.mock.onGet(/\/jobs\//).reply(200, { jobs: [] })
      const router = useRouter()
      await router.push('/template/crm').catch(() => {})

      expect(router.currentRoute.value.name).toBe(name)
      expect(router.currentRoute.value.query).toStrictEqual(query)
      expect(testApp.store.getters['settings/get'].allow_user_templates).toBe(
        true
      )
    }
  )
})
