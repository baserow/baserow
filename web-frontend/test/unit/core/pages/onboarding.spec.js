import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'
import Onboarding from '@baserow/modules/core/pages/onboarding'
import { OnboardingType } from '@baserow/modules/core/onboardingTypes'

const Form = { template: '<div />', methods: { isValid: () => true } }
const Loader = { template: '<div class="slow-loader" />' }

describe('Onboarding page', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.authenticate({ id: 1, preferences: {} })
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  test('is completed before a step keeps the user waiting, and redirects after it', async () => {
    let finishWaiting
    class SlowOnboardingType extends OnboardingType {
      static getType() {
        return 'slow'
      }

      getOrder() {
        return 1
      }

      getFormComponent() {
        return Form
      }

      getPreviewComponent() {
        return Form
      }

      complete() {
        return { ready: false }
      }

      async waitUntilReady(data, responses, callback) {
        callback(null, Loader)
        await new Promise((resolve) => (finishWaiting = resolve))
        responses.slow.ready = true
      }

      getCompletedRoute(data, responses) {
        return { name: 'workspace', query: { ready: responses.slow.ready } }
      }
    }
    const registry = testApp.getRegistry()
    const getAll = registry.getAll.bind(registry)
    vi.spyOn(registry, 'getAll').mockImplementation((namespace) =>
      namespace === 'onboarding'
        ? { slow: new SlowOnboardingType({ app: testApp.getApp() }) }
        : getAll(namespace)
    )
    testApp.mock
      .onPatch('/user/account/')
      .reply(200, { id: 1, completed_onboarding: true })
    const push = vi.fn()
    const wrapper = await testApp.mount(Onboarding, {
      global: { mocks: { $router: { push } } },
    })

    const completing = wrapper.vm.complete()
    await vi.waitFor(() => expect(finishWaiting).toBeTypeOf('function'))
    await flushPromises()

    expect(testApp.mock.history.patch.map(({ data }) => data)).toEqual([
      JSON.stringify({ completed_onboarding: true }),
    ])
    expect(wrapper.find('.slow-loader').exists()).toBe(true)
    expect(push).not.toHaveBeenCalled()

    finishWaiting()
    await completing

    expect(push).toHaveBeenCalledExactlyOnceWith({
      name: 'workspace',
      query: { ready: true },
    })
  })
})
