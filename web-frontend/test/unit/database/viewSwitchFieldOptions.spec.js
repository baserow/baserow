import { TestApp } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'
import { h } from 'vue'
import { NuxtPage } from '#components'
import { registerRealtimeEvents } from '@baserow/modules/database/realtime'
import { clone } from '@baserow/modules/core/utils/object'

const Page = { render: () => h(NuxtPage) }
const settle = async () => {
  for (let i = 0; i < 8; i++) {
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, 5))
  }
}

const grouped = [{ id: 1, field: 2, order: 'ASC', type: 'default' }]
const opt = (values = {}) => ({
  width: 200,
  hidden: false,
  order: 32767,
  aggregation_type: '',
  aggregation_raw_type: '',
  ...values,
})
const options = (hidden = [], width = 200) =>
  Object.fromEntries(
    [1, 2, 3, 4].map((id) => [
      id,
      opt({ hidden: hidden.includes(id), width, order: id }),
    ])
  )
const total = { id: 5, name: 'Total', type: 'text' }
const formula = {
  ...total,
  type: 'formula',
  formula_type: 'text',
  formula: "'a'",
}

describe('Field options while a grid view loads', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => await testApp.afterEach())

  async function givenViews(views, groups = []) {
    const { mockServer, store } = testApp
    const { mock } = mockServer
    mockServer.fakeSettings()
    mockServer.fakeAuthentication()
    const tables = [mockServer.createTable(1), mockServer.createTable(2)]
    const { application } =
      await mockServer.createAppAndWorkspaceWithMultipleTables(tables)
    for (const table of tables) {
      table.database_id = application.id
      mock.onGet(`/database/field-rules/${table.id}/`).reply(200, [])
      const list = Object.entries(views)
        .filter(([, { tableId = 1 }]) => tableId === table.id)
        .map(([id, { groupBys = [] }]) =>
          mockServer.createGridView(application, table, {
            viewId: Number(id),
            groupBys,
          })
        )
      mock.onGet(`/database/views/table/${table.id}/`).reply(200, list)
      mockServer.createFields(application, table, [
        { name: 'Name', type: 'text', primary: true, read_only: false },
        { name: 'Last name', type: 'text', read_only: false },
        { name: 'Notes', type: 'long_text', read_only: false },
        { name: 'Active', type: 'boolean', read_only: false },
      ])
    }
    const server = Object.fromEntries(
      Object.entries(views).map(([id, v]) => [id, clone(v.options)])
    )
    let hold = false
    const pending = []
    const page = { parent: {}, groups, offset: 0, limit: 40 }
    mock
      .onGet(/group-by-data/)
      .reply(200, { pages: [{ ...page, group_count: groups.length }] })
    mock.onGet(/aggregations/).reply(200, {})
    let answerSave = () => [200, {}]
    mock.onPatch(/field-options/).reply(() => answerSave())
    mock.onGet(/^\/database\/views\/grid\/\d+\/$/).reply(({ url, params }) => {
      const id = Number(url.match(/grid\/(\d+)/)[1])
      const data = { count: 0, results: [] }
      if (params.get('include')?.includes('field_options')) {
        data.field_options = clone(server[id])
      }
      if (!hold) return [200, data]
      return new Promise((resolve) => {
        const item = {
          id,
          answer: async (status = 200) => {
            pending.splice(pending.indexOf(item), 1)
            resolve([status, data])
            await settle()
          },
        }
        pending.push(item)
      })
    })
    const url = (id) =>
      `/database/${application.id}/table/${views[id].tableId ?? 1}/${id}`
    const wrapper = await testApp.mount(Page, { route: `${url(1)}?token=fake` })
    await settle()
    const handlers = {}
    registerRealtimeEvents({
      registerEvent: (name, handler) => {
        handlers[name] = handler
      },
    })
    return {
      server,
      pending,
      hold: (value) => {
        hold = value
      },
      onSave: (reply) => {
        answerSave = reply
      },
      async open(id) {
        await testApp._app.$router.push(url(id))
        await settle()
      },
      async emit(event, field) {
        handlers[event](
          { store, app: testApp._app },
          { table_id: 1, field: { table_id: 1, ...field }, related_fields: [] }
        )
        await flushPromises()
      },
      async collapseAll(collapse) {
        store.dispatch('page/view/grid/setGroupByCollapseAll', {
          view: store.getters['view/get'](1),
          fields: store.getters['field/getAll'],
          collapse,
        })
        await flushPromises()
      },
      async toggleField(name) {
        const panel = wrapper.findComponent({ name: 'ViewFieldsContext' })
        await panel.vm.show(wrapper.element)
        await flushPromises()
        await panel
          .findAllComponents({ name: 'SwitchInput' })
          .find((fieldSwitch) => fieldSwitch.text() === name)
          .trigger('click')
        await flushPromises()
      },
      async drain(status) {
        hold = false
        while (pending.length) await pending[0].answer(status)
        await settle()
      },
      state: () => clone(store.getters['page/view/grid/getAllFieldOptions']),
      columns: () =>
        wrapper.findAll('.grid-view__description-name').map((c) => c.text()),
      saved: () => mock.history.patch.map(({ data }) => JSON.parse(data)),
    }
  }

  test.each([
    ['flat', []],
    ['grouped', grouped],
    ['collapsed grouped', grouped, true],
  ])(
    'a field added while the %s grid reloads gets a column and can be hidden',
    async (_, groupBys, collapsed) => {
      const g = await givenViews({ 1: { options: options(), groupBys } })
      g.server[1][5] = opt()
      g.hold(true)
      if (collapsed) await g.collapseAll(true)
      await g.emit('field_created', formula)
      await g.emit('field_created', { id: 6, name: 'Comment', type: 'text' })
      await g.emit('field_created', { id: 7, name: 'Draft', type: 'text' })
      await g.toggleField('Draft')
      await g.drain()
      expect(g.columns()).toEqual(
        expect.arrayContaining(['Last name', 'Total', 'Comment'])
      )
      expect(g.columns()).not.toContain('Draft')

      await g.toggleField('Comment')
      expect(g.columns()).not.toContain('Comment')
      expect(g.saved()[1]).toEqual({ field_options: { 6: { hidden: true } } })
    }
  )

  const group = {
    path: { field_2: 'a' },
    depth: 0,
    row_count: 3,
    sibling_index: 0,
    row_offset: 0,
  }

  test.each([
    ['a flat grid reloads', [], () => {}],
    ['a grouped grid reloads', grouped, () => {}],
    ['all groups collapse', grouped, (g) => g.collapseAll(true)],
    ['all groups expand', grouped, (g) => g.collapseAll(false), [group]],
  ])(
    'a restored field gets a column and a hidden one stays hidden while %s',
    async (_, groupBys, loadAgain, groups) => {
      const g = await givenViews(
        { 1: { options: options(), groupBys } },
        groups
      )
      g.server[1][5] = opt()
      g.hold(true)
      await g.emit('field_restored', total)
      await loadAgain(g)
      await g.toggleField('Notes')
      await g.drain()
      expect(g.columns()).toContain('Total')
      expect(g.columns()).not.toContain('Notes')
    }
  )

  test('a restored field gets a column when a second reload replaces the first', async () => {
    const g = await givenViews({ 1: { options: options() } })
    g.server[1][5] = opt()
    g.hold(true)
    await g.emit('field_restored', total)
    await g.emit('row_orders_recalculated')
    await g.drain()
    expect(g.columns()).toContain('Total')
  })

  test('a restored field can be hidden after its reload failed', async () => {
    const g = await givenViews({ 1: { options: options() } })
    testApp.dontFailOnErrorResponses()
    g.hold(true)
    await g.emit('field_restored', total)
    await g.drain(500)
    await g.toggleField('Total')
    expect(g.state()[5]).toEqual({ hidden: true })
    expect(g.saved()).toEqual([{ field_options: { 5: { hidden: true } } }])
  })

  test.each([
    ['flat, only the opened view hides one', [], [], [3]],
    ['flat, only the previous view hides one', [], [3], []],
    ['grouped, only the opened view hides one', grouped, [], [3]],
  ])(
    'a formula field created in the previous view gets the server options: %s',
    async (_, groupBys, previous, opened) => {
      const g = await givenViews({
        1: { options: options(previous) },
        2: { options: options(opened), groupBys },
      })
      g.server[1][5] = opt({ hidden: previous.length > 0 })
      g.server[2][5] = opt({ hidden: opened.length > 0 })
      g.hold(true)
      await g.emit('field_created', formula)
      await g.open(2)
      while (g.pending.some((p) => p.id === 1)) {
        await g.pending.find((p) => p.id === 1).answer()
      }
      await g.drain()
      expect(g.state()).toEqual(g.server[2])
    }
  )

  test('a formula field is not added to a table opened in the meantime', async () => {
    const g = await givenViews({
      1: { options: options() },
      2: { options: options(), tableId: 2 },
    })
    g.hold(true)
    await g.emit('field_created', formula)
    await g.open(2)
    await g.drain()
    expect(g.columns()).toContain('Last name')
    expect(g.columns()).not.toContain('Total')
  })

  test('reopening a view keeps its newest options when an older answer comes first', async () => {
    const g = await givenViews({
      1: { options: options([2], 111) },
      2: { options: options([3], 222) },
      3: { options: options([4], 333) },
    })
    g.hold(true)
    await g.open(3)
    await g.open(2)
    g.server[3] = options([1, 2], 444)
    await g.open(3)
    await g.pending.find((p) => p.id === 3).answer()
    await g.drain()
    expect(g.state()).toEqual(g.server[3])
  })

  test('a field created after the answer was made is hidden like the server does', async () => {
    const g = await givenViews({
      1: { options: options() },
      2: { options: options([3]) },
    })
    g.hold(true)
    await g.open(2)
    await g.emit('field_created', total)
    await g.drain()
    expect(g.state()[3].hidden).toBe(true)
    expect(g.state()[5].hidden).toBe(true)
  })

  test('a late answer of the previous view does not remove the grouping', async () => {
    const g = await givenViews({
      1: { options: options() },
      2: { options: options(), groupBys: grouped },
    })
    const { store, _app: app } = testApp
    const fetchView = (id) =>
      app.$registry
        .get('view', 'grid')
        .fetch(
          { store, app },
          store.getters['application/getAll'][0],
          store.getters['view/get'](id),
          store.getters['field/getAll'],
          'page/'
        )
    g.hold(true)
    const late = fetchView(1)
    await flushPromises()
    g.hold(false)
    await fetchView(2)
    await g.drain()
    await late
    expect(store.getters['page/view/grid/getActiveGroupBys']).toMatchObject(
      grouped
    )
  })

  test('a reload still queued for the previous view does not change the opened one', async () => {
    const g = await givenViews({
      1: { options: options([3]), groupBys: grouped },
      2: { options: options([4]) },
    })
    g.hold(true)
    await g.emit('row_orders_recalculated')
    await g.emit('row_orders_recalculated')
    await g.open(2)
    await g.pending.find((p) => p.id === 2).answer()
    await g.drain()
    expect(testApp.store.getters['page/view/grid/getActiveGroupBys']).toEqual(
      []
    )
    expect(g.state()).toEqual(g.server[2])
  })

  test('a failed save in the previous view does not change the opened one', async () => {
    const g = await givenViews({
      1: { options: options() },
      2: { options: options([4]) },
    })
    testApp.dontFailOnErrorResponses()
    let failSave
    g.onSave(() => new Promise((resolve) => (failSave = () => resolve([500]))))
    await g.toggleField('Active')
    await g.open(2)
    failSave()
    await settle()
    expect(g.state()).toEqual(g.server[2])
  })
})
