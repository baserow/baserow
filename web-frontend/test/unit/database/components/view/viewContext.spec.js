import { TestApp } from '@baserow/test/helpers/testApp'
import ViewContext from '@baserow/modules/database/components/view/ViewContext'
import flushPromises from 'flush-promises'

describe('ViewContext', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  test.each([
    [
      'opens the copy for someone who stayed',
      false,
      [
        {
          name: 'database-table',
          params: { databaseId: 5, tableId: 10, viewId: 2 },
        },
      ],
    ],
    ['leaves someone who left the table where they are', true, []],
  ])('a finished duplicate %s', async (_label, left, destinations) => {
    let answer
    testApp.mock
      .onPost('/database/views/1/duplicate/')
      .reply(() => new Promise((resolve) => (answer = resolve)))
    const view = { id: 1, type: 'grid', table_id: 10, default_row_values: [] }
    const wrapper = await testApp.mount(ViewContext, {
      props: {
        view,
        table: { id: 10, database_id: 5 },
        database: { id: 5, workspace: { id: 9 } },
      },
      global: {
        stubs: {
          ExportTableModal: true,
          ImportFileModal: true,
          WebhookModal: true,
          DefaultValuesModal: true,
          CopyViewConfigurationModal: true,
        },
      },
    })
    const push = vi.spyOn(wrapper.vm.$router, 'push').mockResolvedValue()

    const duplicating = wrapper.vm.duplicateView()
    await flushPromises()
    if (left) {
      wrapper.unmount()
    }
    answer([200, { ...view, id: 2 }])
    await duplicating

    expect(push.mock.calls.map(([destination]) => destination)).toEqual(
      destinations
    )
  })
})
