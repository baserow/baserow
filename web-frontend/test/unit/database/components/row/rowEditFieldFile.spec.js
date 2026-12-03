import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditFieldFile from '@baserow/modules/database/components/row/RowEditFieldFile'

describe('RowEditFieldFile', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('ignores an upload that finishes after the row value is gone', async () => {
    let resolveUpload
    const uploadFile = () =>
      new Promise((resolve) => {
        resolveUpload = resolve
      })
    const wrapper = await testApp.mount(RowEditFieldFile, {
      props: {
        field: { id: 1, name: 'Files', type: 'file' },
        value: [],
        readOnly: false,
        workspaceId: 0,
        uploadFile,
      },
    })

    const uploading = wrapper.vm.filesAdded({
      target: { files: [new File(['x'], 'a.txt')] },
    })
    await flushPromises()
    // The row modal is closed while the file is still uploading.
    await wrapper.setProps({ value: undefined })
    resolveUpload({ data: { name: 'a.txt', original_name: 'a.txt' } })
    await uploading

    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.vm.filesInProgress).toEqual([])
  })
})
