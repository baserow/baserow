import { TestApp } from '@baserow/test/helpers/testApp'
import FormViewImageUpload from '@baserow/modules/database/components/view/form/FormViewImageUpload'
import flushPromises from 'flush-promises'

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
    expect(wrapper.classes()).not.toContain('form-view__file--error')
  })

  test('an earlier upload ending keeps the drop state of a file still over the area', async () => {
    let failUpload
    testApp.mock
      .onPost('/user-files/upload-file/')
      .reply(() => new Promise((resolve) => (failUpload = resolve)))
    const wrapper = await testApp.mount(FormViewImageUpload)
    const image = new File(['x'], 'photo.png', { type: 'image/png' })

    await wrapper.trigger('dragenter')
    await wrapper.trigger('drop', { dataTransfer: { files: [image] } })
    await wrapper.trigger('dragenter')
    await flushPromises()

    failUpload([500, { error: 'ERROR', detail: 'x' }])
    await flushPromises()
    expect(wrapper.classes()).toContain('form-view__file--dragging')

    await wrapper.trigger('dragleave')
    expect(wrapper.classes()).not.toContain('form-view__file--dragging')
  })

  test('an upload in progress shows one label at a time while other files are dragged or dropped on the area', async () => {
    let onUploadProgress
    testApp.mock.onPost('/user-files/upload-file/').reply((config) => {
      onUploadProgress = config.onUploadProgress
      return new Promise(() => {})
    })
    const wrapper = await testApp.mount(FormViewImageUpload)
    const image = new File(['x'], 'photo.png', { type: 'image/png' })
    const notAnImage = new File(['x'], 'notes.txt', { type: 'text/plain' })
    const shownStates = () =>
      ['dragging', 'uploading', 'error'].filter((state) =>
        wrapper.classes().includes(`form-view__file--${state}`)
      )

    await wrapper.trigger('drop', { dataTransfer: { files: [image] } })
    await flushPromises()
    onUploadProgress({ loaded: 1, total: 4 })
    await flushPromises()
    expect(shownStates()).toEqual(['uploading'])

    await wrapper.trigger('dragenter')
    onUploadProgress({ loaded: 2, total: 4 })
    await flushPromises()
    expect(shownStates()).toEqual(['dragging'])

    await wrapper.trigger('dragleave')
    expect(shownStates()).toEqual(['uploading'])

    await wrapper.trigger('drop', { dataTransfer: { files: [notAnImage] } })
    onUploadProgress({ loaded: 3, total: 4 })
    await flushPromises()
    expect(shownStates()).toEqual(['uploading'])
  })
})
