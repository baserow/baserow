import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditFieldFile from '@baserow/modules/database/components/row/RowEditFieldFile'
import RowEditSingleFileReadOnly from '@baserow/modules/database/components/row/RowEditSingleFileReadOnly'

describe('RowEditFieldFile', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const startUpload = async () => {
    const upload = {}
    const uploadFile = () =>
      new Promise((resolve, reject) => {
        upload.resolve = resolve
        upload.reject = reject
      })
    const wrapper = await testApp.mount(RowEditFieldFile, {
      props: {
        field: { id: 1, name: 'Files', type: 'file' },
        row: { id: 1, field_1: [] },
        value: [],
        readOnly: false,
        workspaceId: 0,
        uploadFile,
      },
    })
    upload.done = wrapper.vm.filesAdded({
      target: { files: [new File(['x'], 'a.txt')] },
    })
    await flushPromises()
    upload.succeed = async () => {
      upload.resolve({ data: { name: 'a.txt', original_name: 'a.txt' } })
      await upload.done
    }
    upload.fail = async () => {
      const handler = {
        getMessage: () => ({ message: 'Failed' }),
        handled() {},
      }
      upload.reject({ handler })
      await upload.done
    }
    return { wrapper, upload }
  }

  test('stops the remaining uploads when the user moves to another row', async () => {
    let finishFirstUpload = null
    const uploadFile = vi.fn(
      () => new Promise((resolve) => (finishFirstUpload = resolve))
    )
    const wrapper = await testApp.mount(RowEditFieldFile, {
      props: {
        field: { id: 1, name: 'Files', type: 'file' },
        row: { id: 1, field_1: [] },
        value: [],
        readOnly: false,
        workspaceId: 0,
        uploadFile,
      },
    })
    const done = wrapper.vm.filesAdded({
      target: { files: [new File(['x'], 'a.txt'), new File(['y'], 'b.txt')] },
    })
    await flushPromises()
    wrapper.unmount()
    finishFirstUpload({ data: { name: 'a.txt', original_name: 'a.txt' } })
    await done

    expect(uploadFile).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('update')).toBeUndefined()
  })

  // Closing the row modal clears its row.
  const closedRow = { row: {}, value: undefined }

  test('adds an upload that finishes on the same row', async () => {
    const { wrapper, upload } = await startUpload()
    await upload.succeed()

    expect(wrapper.emitted('update')[0][0]).toEqual([
      { name: 'a.txt', visible_name: 'a.txt' },
    ])
    expect(wrapper.vm.filesInProgress).toEqual([])
  })

  test('ignores an upload that finishes after the row modal closed', async () => {
    const { wrapper, upload } = await startUpload()
    await wrapper.setProps(closedRow)
    await upload.succeed()

    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.vm.filesInProgress).toEqual([])
  })

  test('ignores an upload that fails after the row modal closed', async () => {
    const { wrapper, upload } = await startUpload()
    await wrapper.setProps(closedRow)
    await upload.fail()

    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.vm.filesInProgress).toEqual([])
  })

  test('stops an upload when the user moves to another row', async () => {
    const otherFiles = [
      { name: 'b.txt', visible_name: 'b.txt', url: 'http://localhost/b.txt' },
    ]
    const { wrapper, upload } = await startUpload()
    await wrapper.setProps({
      row: { id: 2, field_1: otherFiles },
      value: otherFiles,
    })

    // The other row never shows the upload, and doesn't get the file.
    expect(wrapper.vm.files).toEqual(otherFiles)
    await upload.succeed()
    expect(wrapper.emitted('update')).toBeUndefined()
  })

  test('shows a single file formula value, and nothing once it is empty', async () => {
    const file = {
      name: 'scan.pdf',
      visible_name: 'scan.pdf',
      url: 'http://localhost/scan.pdf',
    }
    const errorHandler = vi.fn()
    const wrapper = await testApp.mount(RowEditSingleFileReadOnly, {
      props: {
        field: { id: 2, name: 'First scan', type: 'formula' },
        value: file,
        workspaceId: 0,
      },
      global: { config: { errorHandler } },
    })
    const items = () => wrapper.findAll('.field-file__item')
    expect(items()).toHaveLength(1)

    await wrapper.setProps(closedRow)
    expect(items()).toHaveLength(0)

    await wrapper.setProps({ value: null })
    expect(items()).toHaveLength(0)
    expect(errorHandler).not.toHaveBeenCalled()
  })
})
