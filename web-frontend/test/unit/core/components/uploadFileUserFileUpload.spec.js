import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import UploadFileDropzone from '@baserow/modules/core/components/files/UploadFileDropzone'
import UploadFileUserFileUpload from '@baserow/modules/core/components/files/UploadFileUserFileUpload'
import { generateThumbnail } from '@baserow/modules/core/utils/image'

vi.mock('@baserow/modules/core/utils/image', () => ({
  generateThumbnail: vi.fn(),
}))

const THUMBNAIL = 'data:image/png;base64,dGh1bWI='

describe('UploadFileUserFileUpload', () => {
  let testApp = null
  let readers = null
  let finishThumbnail = null

  beforeEach(() => {
    testApp = new TestApp()
    readers = []
    vi.stubGlobal(
      'FileReader',
      class {
        constructor() {
          readers.push(this)
        }

        readAsDataURL() {}
      }
    )
    generateThumbnail.mockImplementation(
      () => new Promise((resolve) => (finishThumbnail = resolve))
    )
  })

  afterEach(async () => {
    vi.unstubAllGlobals()
    await testApp.afterEach()
  })

  // Returns the promise of the `onload` handler, so that a test fails if it rejects.
  const mountWithPendingThumbnail = async () => {
    const wrapper = await testApp.mount(UploadFileUserFileUpload, {
      props: { uploadFile: vi.fn() },
    })
    const file = new File(['image'], 'photo.png', { type: 'image/png' })
    wrapper
      .findComponent(UploadFileDropzone)
      .vm.$emit('input', { target: { files: [file] } })
    await flushPromises()
    return { wrapper, loaded: readers[0].onload() }
  }

  test('shows the thumbnail of a chosen image', async () => {
    const { wrapper, loaded } = await mountWithPendingThumbnail()
    expect(wrapper.find('img').attributes('src')).toBeUndefined()

    finishThumbnail(THUMBNAIL)
    await loaded
    await flushPromises()

    expect(wrapper.find('img').attributes('src')).toBe(THUMBNAIL)
  })

  test('the thumbnail can finish after the file has been removed', async () => {
    const { wrapper, loaded } = await mountWithPendingThumbnail()
    await wrapper.find('.upload-files__state-link').trigger('click')
    expect(wrapper.find('img').exists()).toBe(false)

    finishThumbnail(THUMBNAIL)

    await expect(loaded).resolves.toBeUndefined()
  })

  test('the thumbnail can finish after the modal has been closed', async () => {
    const { wrapper, loaded } = await mountWithPendingThumbnail()
    wrapper.unmount()

    finishThumbnail(THUMBNAIL)

    await expect(loaded).resolves.toBeUndefined()
  })
})
