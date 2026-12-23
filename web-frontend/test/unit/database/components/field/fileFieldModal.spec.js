import { TestApp } from '@baserow/test/helpers/testApp'
import FileFieldModal from '@baserow/modules/database/components/field/FileFieldModal'

describe('File preview controls', () => {
  let testApp
  const files = ['First.txt', 'Second.txt'].map((name) => ({
    name,
    visible_name: name,
    mime_type: 'text/plain',
    url: 'https://example.com/' + name,
  }))

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('pressing a control does not dismiss the preview before its click', async () => {
    const wrapper = await testApp.mount(FileFieldModal, {
      props: { files, readOnly: false },
    })
    await wrapper.vm.show()
    await wrapper.vm.$nextTick()

    const next = wrapper.get('button.file-field-modal__body-nav--next')
    expect(next.attributes()).toMatchObject({
      type: 'button',
      'aria-label': 'fileFieldModal.next',
    })
    await next.get('i').trigger('mousedown')
    await next.trigger('click')
    expect(wrapper.emitted('hidden')).toBeUndefined()
    expect(
      wrapper.get('.file-field-modal__nav-link.active').attributes('aria-label')
    ).toBe('Second.txt')
    expect(
      wrapper.get('a.file-field-modal__action').attributes()
    ).toMatchObject({
      'aria-label': 'action.download',
      download: 'Second.txt',
    })

    const remove = wrapper.get('button.file-field-modal__action')
    await remove.trigger('mousedown')
    await remove.trigger('click')
    expect(wrapper.emitted('removed')).toEqual([[1]])
    await wrapper.setProps({ readOnly: true })
    expect(wrapper.find('.file-field-modal__rename').exists()).toBe(false)
    expect(wrapper.find('button.file-field-modal__action').exists()).toBe(false)
    const close = wrapper.get('button.file-field-modal__close')
    await close.trigger('mousedown')
    expect(wrapper.emitted('hidden')).toBeUndefined()
    await close.trigger('click')
    expect(wrapper.emitted('hidden')).toHaveLength(1)
  })
})
