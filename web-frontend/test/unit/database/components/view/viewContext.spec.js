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

  const view = { id: 1, type: 'grid', table_id: 10, default_row_values: [] }

  const selectTable = (id) =>
    testApp.store.dispatch('table/forceSelect', {
      database: { id: 5, tables: [] },
      table: { id, _: {} },
    })

  const mountMenu = async () => {
    await selectTable(10)
    const wrapper = await testApp.mount(ViewContext, {
      props: {
        view,
        table: { id: 10, database_id: 5 },
        database: { id: 5, workspace: { id: 9 } },
      },
    })
    const push = vi.spyOn(wrapper.vm.$router, 'push').mockResolvedValue()
    return { wrapper, push }
  }

  const copy = {
    name: 'database-table',
    params: { databaseId: 5, tableId: 10, viewId: 2 },
  }

  test.each([
    ['opens the copy for someone who stayed', () => {}, [copy]],
    [
      'opens the copy when a search hides the menu',
      (wrapper) => wrapper.unmount(),
      [copy],
    ],
    [
      'leaves someone opening another table where they are',
      () => selectTable(20),
      [],
    ],
  ])('a finished duplicate %s', async (_label, leave, destinations) => {
    let answer
    testApp.mock
      .onPost('/database/views/1/duplicate/')
      .reply(() => new Promise((resolve) => (answer = resolve)))
    const { wrapper, push } = await mountMenu()

    const duplicating = wrapper.vm.duplicateView()
    await flushPromises()
    await leave(wrapper)
    answer([200, { ...view, id: 2 }])
    await duplicating

    expect(push.mock.calls.map(([destination]) => destination)).toEqual(
      destinations
    )
  })

  test('an unexpected error does not leave Duplicate or Delete loading', async () => {
    const { wrapper } = await mountMenu()
    const hide = vi.spyOn(wrapper.vm.$refs.context, 'hide')
    vi.spyOn(testApp.store, 'dispatch').mockRejectedValue(new Error('broken'))

    await expect(wrapper.vm.duplicateView()).rejects.toThrow('broken')
    await expect(wrapper.vm.deleteView()).rejects.toThrow('broken')

    expect(hide).toHaveBeenCalledOnce()
    expect(wrapper.vm.duplicateLoading).toBe(false)
    expect(wrapper.vm.deleteLoading).toBe(false)
  })

  test('a refused duplicate shows one toast and stays on the view', async () => {
    testApp.dontFailOnErrorResponses()
    testApp.mock
      .onPost('/database/views/1/duplicate/')
      .reply(400, { error: 'ERROR_X', detail: 'Duplicate refused.' })
    const { wrapper, push } = await mountMenu()

    await wrapper.vm.duplicateView()

    expect(
      testApp.store.state.toast.items.map(({ message }) => message)
    ).toEqual(['Duplicate refused.'])
    expect(push).not.toHaveBeenCalled()
    expect(wrapper.vm.duplicateLoading).toBe(false)
  })
})
