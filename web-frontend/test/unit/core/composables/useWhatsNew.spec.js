import { defineComponent } from 'vue'
import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import { useWhatsNew } from '@baserow/modules/core/composables/useWhatsNew'
import { WHATS_NEW_RELEASES } from '@baserow/modules/core/whatsNew'

const WhatsNew = defineComponent({
  setup() {
    return useWhatsNew()
  },
  template: '<div>{{ unseenCount }}</div>',
})

const ids = WHATS_NEW_RELEASES.flatMap((release) =>
  release.features.map((feature) => feature.id)
)

describe('useWhatsNew', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.store.dispatch('auth/forceSetUserData', {
      user: {
        id: 1,
        // A feature that no longer ships, and one that still does.
        preferences: { whats_new_seen: ['removed-feature', ids[0]] },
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

  test('counts unseen features and stores only shipped ids', async () => {
    testApp.mock
      .onPatch('/user/preferences/')
      .reply((config) => [200, JSON.parse(config.data)])
    const wrapper = await testApp.mount(WhatsNew)
    expect(wrapper.text()).toBe(String(ids.length - 1))

    wrapper.vm.markSeen([ids[1], ids[0]])
    await flushPromises()

    expect(wrapper.text()).toBe(String(ids.length - 2))
    expect(JSON.parse(testApp.mock.history.patch[0].data)).toEqual({
      whats_new_seen: [ids[0], ids[1]],
    })

    // Seeing features again doesn't send another request.
    wrapper.vm.markSeen([ids[1]])
    await flushPromises()
    expect(testApp.mock.history.patch).toHaveLength(1)
  })
})
