import { TestApp } from '@baserow/test/helpers/testApp'
import Table from '@baserow/modules/database/components/table/Table'

describe('Table refresh without a selected view', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('still runs the callback of the realtime event', async () => {
    const wrapper = await testApp.mount(Table, {
      props: {
        database: { id: 1, workspace: { id: 1 } },
        table: { id: 1 },
        fields: [],
        views: [],
        view: undefined,
        tableLoading: false,
        readOnly: true,
      },
    })
    const callback = vi.fn()

    await wrapper.vm.refresh({ tableId: 1, callback })

    expect(callback).toHaveBeenCalledTimes(1)
  })
})
