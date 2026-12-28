import { defineComponent } from 'vue'
import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import { useWhatsNew } from '@baserow/modules/core/composables/useWhatsNew'
import { WHATS_NEW_RELEASES } from '@baserow/modules/core/whatsNew'

const WhatsNew = defineComponent({
  setup() {
    return useWhatsNew()
  },
  template: '<div>{{ hasUnseen }}</div>',
})

const latest = WHATS_NEW_RELEASES[0].features.map((feature) => feature.id)
// Not part of the newest release, like a feature of an older one.
const older = 'older-feature'

describe('useWhatsNew', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.store.dispatch('auth/forceSetUserData', {
      user: {
        id: 1,
        // A feature of an older release, and one of the newest.
        preferences: { whats_new_seen: [older, latest[0]] },
      },
      access_token:
        `eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ1c2VybmFtZSI6ImpvaG5AZXhhb` +
        `XBsZS5jb20iLCJpYXQiOjE2NjAyOTEwODYsImV4cCI6MTY2MDI5NDY4NiwianRpIjo` +
        `iNDZmNzUwZWUtMTJhMS00N2UzLWJiNzQtMDIwYWM4Njg3YWMzIiwidXNlcl9pZCI6M` +
        `iwidXNlcl9wcm9maWxlX2lkIjpbMl0sIm9yaWdfaWF0IjoxNjYwMjkxMDg2fQ.RQ-M` +
        `NQdDR9zTi8CbbQkRrwNsyDa5CldQI83Uid1l9So`,
    })
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('only announces the newest release until it is seen', async () => {
    testApp.mock
      .onPatch('/user/preferences/')
      .reply((config) => [200, JSON.parse(config.data)])
    const wrapper = await testApp.mount(WhatsNew)
    expect(wrapper.text()).toBe('true')

    wrapper.vm.markLatestSeen()
    await flushPromises()

    // Older releases don't keep the announcement around.
    expect(wrapper.text()).toBe('false')
    // The ids already seen are kept, so the store stays complete.
    expect(JSON.parse(testApp.mock.history.patch[0].data)).toEqual({
      whats_new_seen: [older, ...latest],
    })

    // Seeing the release again doesn't send another request.
    wrapper.vm.markLatestSeen()
    await flushPromises()
    expect(testApp.mock.history.patch).toHaveLength(1)
  })
})
