import { TestApp } from '@baserow/test/helpers/testApp'
import EnablePasswordModal from '@baserow/modules/database/components/view/public/EnablePasswordModal'
import flushPromises from 'flush-promises'

test('a password refused after leaving the table shows the message once', async () => {
  const testApp = new TestApp()
  testApp.dontFailOnErrorResponses()
  let answer
  testApp.mock
    .onPatch('/database/views/1/')
    .reply(() => new Promise((resolve) => (answer = resolve)))
  const wrapper = await testApp.mount(EnablePasswordModal, {
    props: { view: { id: 1, public_view_has_password: false } },
  })

  const saving = wrapper.vm.setPassword()
  await flushPromises()
  wrapper.unmount()
  answer([400, { error: 'ERROR_X', detail: 'Password refused.' }])
  await saving

  expect(testApp.store.state.toast.items.map(({ message }) => message)).toEqual(
    ['Password refused.']
  )
  await testApp.afterEach()
})
