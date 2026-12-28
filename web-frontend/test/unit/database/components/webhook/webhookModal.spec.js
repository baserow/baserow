import { TestApp } from '@baserow/test/helpers/testApp'
import WebhookModal from '@baserow/modules/database/components/webhook/WebhookModal'
import flushPromises from 'flush-promises'

describe('WebhookModal', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
    testApp.dontFailOnErrorResponses()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    [
      'closing the window',
      async (wrapper) => {
        wrapper.vm.hide()
        await vi.waitUntil(() => !wrapper.vm.$refs.modal.isOpen())
      },
    ],
    ['leaving the page', (wrapper) => wrapper.unmount()],
  ])(
    'a list that fails to load after %s shows no toast',
    async (_label, leave) => {
      let answer
      testApp.mock
        .onGet('/database/webhooks/table/10/')
        .reply(() => new Promise((resolve) => (answer = resolve)))
      const wrapper = await testApp.mount(WebhookModal, {
        props: {
          table: { id: 10 },
          database: { id: 5, workspace: { id: 9 } },
          fields: [],
          views: [],
        },
      })
      wrapper.vm.show()
      await flushPromises()

      await leave(wrapper)
      answer([500, {}])
      await flushPromises()

      expect(testApp.store.state.toast.items).toEqual([])
      expect(wrapper.vm.error.visible).toBe(true)
    }
  )
})
