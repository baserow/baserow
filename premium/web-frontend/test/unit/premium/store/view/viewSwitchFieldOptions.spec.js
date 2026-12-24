import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import flushPromises from 'flush-promises'
import { clone } from '@baserow/modules/core/utils/object'

const options = (hidden, order) =>
  Object.fromEntries(
    [1, 2, 3].map((id) => [id, { hidden: hidden.includes(id), order }])
  )

describe.each([
  ['kanban', { single_select_field: 3 }, { rows: {} }],
  ['calendar', { date_field: 2 }, { rows: {} }],
  ['gallery', {}, { count: 0, results: [] }],
])('%s field options when switching views', (type, viewValues, answer) => {
  let testApp
  beforeEach(() => {
    testApp = new PremiumTestApp()
  })
  afterEach(async () => await testApp.afterEach())

  async function given(server) {
    const { mockServer, store } = testApp
    const { mock } = mockServer
    const table = mockServer.createTable()
    mock.onGet(`/database/field-rules/${table.id}/`).reply(200, [])
    const { application } = await mockServer.createAppAndWorkspace(table)
    const views = Object.keys(server).map((id) => ({
      ...mockServer.createGridView(application, table, {
        viewType: type,
        viewId: Number(id),
      }),
      ...viewValues,
    }))
    mock.onGet(`/database/views/table/${table.id}/`).reply(200, views)
    mockServer.createFields(application, table, [
      { name: 'Name', type: 'text', primary: true },
      {
        name: 'Date',
        type: 'date',
        date_format: 'ISO',
        date_include_time: false,
        date_force_timezone: 'UTC',
      },
      { name: 'Status', type: 'single_select', select_options: [] },
    ])
    await store.dispatch('view/fetchAll', table)
    await store.dispatch('field/fetchAll', { table })
    const pending = []
    const url = new RegExp(`^/database/views/${type}/(\\d+)/$`)
    mock.onGet(url).reply((config) => {
      const id = Number(config.url.match(url)[1])
      const data = { ...clone(answer), field_options: clone(server[id]) }
      return new Promise((resolve) => {
        const item = {
          id,
          answer: async () => {
            pending.splice(pending.indexOf(item), 1)
            resolve([200, data])
            await flushPromises()
          },
        }
        pending.push(item)
      })
    })
    const viewType = testApp._app.$registry.get('view', type)
    return {
      pending,
      server,
      async open(id) {
        const { view } = await store.dispatch('view/selectById', id)
        viewType.fetch(
          { store, app: testApp._app },
          application,
          view,
          store.getters['field/getAll'],
          'page/'
        )
        await flushPromises()
      },
      state: () => clone(store.getters[`page/view/${type}/getAllFieldOptions`]),
    }
  }

  test('reopening keeps the newest options when an older answer comes first', async () => {
    const g = await given({
      1: options([1], 1),
      2: options([2], 2),
      3: options([3], 3),
    })
    await g.open(1)
    await g.pending[0].answer()
    await g.open(3)
    await g.open(2)
    g.server[3] = options([1, 2], 4)
    await g.open(3)
    expect(g.pending.map((p) => p.id)).toEqual([3, 2, 3])
    await g.pending[0].answer()
    await g.pending[0].answer()
    await g.pending[0].answer()
    expect(g.state()).toEqual(g.server[3])
  })

  test('a failed save in the previous view does not change the opened one', async () => {
    const g = await given({ 1: options([], 1), 2: options([3], 2) })
    const { store, mock } = testApp
    testApp.dontFailOnErrorResponses()
    let failSaves
    const failing = new Promise((resolve) => {
      failSaves = () => resolve([500])
    })
    mock.onPatch(/field-options/).reply(() => failing)
    await g.open(1)
    await g.pending[0].answer()
    const path = `page/view/${type}`
    const saves = [
      store.dispatch(`${path}/updateFieldOptionsOfField`, {
        field: store.getters['field/get'](3),
        values: { hidden: true },
        oldValues: { hidden: false },
      }),
      store.dispatch(`${path}/updateFieldOptionsOrder`, { order: [3, 2, 1] }),
    ]
    await g.open(2)
    await g.pending[0].answer()
    failSaves()
    await Promise.allSettled(saves)
    expect(g.state()).toEqual(g.server[2])
  })
})
