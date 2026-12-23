import { TestApp } from '@baserow/test/helpers/testApp'

describe('view store', () => {
  let testApp
  let store

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const openTable = async (id, views) => {
    testApp.mock.onGet(`/database/views/table/${id}/`).reply(200, views)
    await store.dispatch('view/fetchAll', { id })
    return store.getters['view/getAll']
  }

  const gridView = (id, name) => ({
    id,
    name,
    type: 'grid',
    order: id,
    ownership_type: 'collaborative',
  })

  test.each([
    ['saved change', 'update', 200, undefined],
    ['refused change', 'update', 400, 400],
    ['delete', 'delete', 204, undefined],
    ['create', 'create', 200, undefined],
    ['duplicate', 'duplicate', 200, undefined],
    ['refused reorder', 'order', 400, 400],
  ])(
    'a %s that finishes after opening another table leaves its views alone',
    async (_label, action, status, reportedStatus) => {
      const table = { id: 10 }
      const [view] = await openTable(10, [gridView(1, 'Weekly plan')])
      let answer
      testApp.mock
        .onAny(/\/views\/(1|table\/10)\//)
        .reply(() => new Promise((resolve) => (answer = resolve)))
      const payload = {
        update: { view, values: { name: 'Renamed' } },
        create: { type: 'grid', table, values: {} },
        order: {
          table,
          ownershipType: 'collaborative',
          order: [1],
          oldOrder: [1],
        },
      }[action]

      const request = store.dispatch(`view/${action}`, payload ?? view).then(
        () => undefined,
        (error) => error.response?.status ?? error
      )
      await openTable(20, [gridView(2, 'Team list'), gridView(3, 'Offices')])
      answer([status, { ...gridView(4, 'Weekly plan 2'), table_id: 10 }])

      expect(await request).toBe(reportedStatus)
      expect(
        store.getters['view/getAll'].map(({ name, order }) => [name, order])
      ).toEqual([
        ['Team list', 2],
        ['Offices', 3],
      ])
    }
  )

  test('create returns a prepared view after opening another table', async () => {
    await openTable(20, [gridView(2, 'Team list')])
    testApp.mock
      .onPost('/database/views/table/10/')
      .reply(200, { ...gridView(4, 'Weekly plan 2'), table_id: 10 })

    const { view } = await store.dispatch('view/create', {
      type: 'grid',
      table: { id: 10 },
      values: {},
    })

    expect(view._).toMatchObject({ selected: false, loading: false })
  })
})
