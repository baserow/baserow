import { TestApp } from '@baserow/test/helpers/testApp'
import EnablePasswordModal from '@baserow/modules/database/components/view/public/EnablePasswordModal'
import flushPromises from 'flush-promises'

describe('EnablePasswordModal', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
    testApp.dontFailOnErrorResponses()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    ['with the window open in the window', () => {}, [], 'Password refused.'],
    [
      'after closing the window as one toast',
      async (wrapper) => {
        wrapper.vm.hide()
        await vi.waitUntil(() => !wrapper.vm.$refs.modal.isOpen())
      },
      ['Password refused.'],
      '',
    ],
    [
      'after leaving the table as one toast',
      (wrapper) => wrapper.unmount(),
      ['Password refused.'],
      '',
    ],
  ])(
    'shows a password refused %s',
    async (_label, leave, toasts, windowMessage) => {
      let answer
      testApp.mock
        .onPatch('/database/views/1/')
        .reply(() => new Promise((resolve) => (answer = resolve)))
      const wrapper = await testApp.mount(EnablePasswordModal, {
        props: { view: { id: 1, public_view_has_password: false } },
      })
      wrapper.vm.show()
      await flushPromises()

      const saving = wrapper.vm.setPassword()
      await flushPromises()
      await leave(wrapper)
      answer([400, { error: 'ERROR_X', detail: 'Password refused.' }])
      await saving

      expect(
        testApp.store.state.toast.items.map(({ message }) => message)
      ).toEqual(toasts)
      expect(wrapper.vm.error.message).toBe(windowMessage)
    }
  )
})
