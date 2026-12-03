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

  const uploadAndChangeRow = async (newProps) => {
    let resolveUpload
    const uploadFile = () =>
      new Promise((resolve) => {
        resolveUpload = resolve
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

    const uploading = wrapper.vm.filesAdded({
      target: { files: [new File(['x'], 'a.txt')] },
    })
    await flushPromises()
    await wrapper.setProps(newProps)
    resolveUpload({ data: { name: 'a.txt', original_name: 'a.txt' } })
    await uploading
    return wrapper
  }

  test('ignores an upload that finishes after the row modal closed', async () => {
    // Closing the row modal clears its row.
    const wrapper = await uploadAndChangeRow({ row: {}, value: undefined })

    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.vm.filesInProgress).toEqual([])
  })

  test('does not add an upload to the next row the user moved to', async () => {
    const otherFiles = [
      { name: 'b.txt', visible_name: 'b.txt', url: 'http://localhost/b.txt' },
    ]
    const wrapper = await uploadAndChangeRow({
      row: { id: 2, field_1: otherFiles },
      value: otherFiles,
    })

    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.vm.filesInProgress).toEqual([])
  })
})
