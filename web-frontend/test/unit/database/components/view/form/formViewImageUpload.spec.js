import { TestApp } from '@baserow/test/helpers/testApp'
import FormViewImageUpload from '@baserow/modules/database/components/view/form/FormViewImageUpload'

describe('FormViewImageUpload', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
  })

  test('the drop state shows while a file is over the area and clears when it leaves or is dropped', async () => {
    const wrapper = await testApp.mount(FormViewImageUpload)
    const notAnImage = new File(['x'], 'notes.txt', { type: 'text/plain' })

    await wrapper.trigger('dragenter')
    expect(wrapper.classes()).toContain('form-view__file--dragging')

    await wrapper.trigger('dragleave')
    expect(wrapper.classes()).not.toContain('form-view__file--dragging')

    await wrapper.trigger('dragenter')
    await wrapper.trigger('drop', { dataTransfer: { files: [notAnImage] } })
    expect(wrapper.classes()).not.toContain('form-view__file--dragging')

    await wrapper.trigger('dragenter')
    expect(wrapper.classes()).toContain('form-view__file--dragging')
  })
})
