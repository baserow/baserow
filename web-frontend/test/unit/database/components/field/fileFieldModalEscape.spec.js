import { flushPromises } from '@vue/test-utils'
import FileFieldModal from '@baserow/modules/database/components/field/FileFieldModal'
import { TestApp } from '@baserow/test/helpers/testApp'

test('Escape finishes renaming a file before closing its preview', async () => {
  const testApp = new TestApp()
  try {
    const wrapper = await testApp.mount(FileFieldModal, {
      global: { stubs: { Teleport: false } },
      props: {
        readOnly: false,
        files: ['first', 'second'].map((name) => ({
          name,
          visible_name: name,
          mime_type: 'application/octet-stream',
          url: 'https://example.org/' + name,
        })),
      },
    })
    wrapper.vm.show()
    await flushPromises()
    await testApp.body.get('.file-field-modal__rename').trigger('click')
    await flushPromises()

    const name = testApp.body.get('[contenteditable="true"]')
    await name.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(testApp.body.find('[contenteditable="true"]').exists()).toBe(false)
    expect(wrapper.emitted('hidden')).toBeUndefined()

    window.dispatchEvent(new KeyboardEvent('keyup', { key: 'ArrowRight' }))
    await flushPromises()
    expect(testApp.body.get('.file-field-modal__name').text()).toBe('second')

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('hidden')).toHaveLength(1)
  } finally {
    await testApp.afterEach()
  }
})
