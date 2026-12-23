import { TestApp } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'
import { vi } from 'vitest'

const fields = [
  { id: 1, type: 'text', primary: true, _: { type: { type: 'text' } } },
]
const row = (id) => ({ id, order: `${id}.00`, field_1: `Row ${id}` })
const endOfGrid = 430 * 33 - 600

describe('Adding rows at the end while the rows of a grid load', () => {
  let testApp, store, view, savedRows, loading, saving, loadStatus

  const get = (name) => store.getters[`grid/${name}`]
  const ids = (rows) => rows.map(({ id }) => id)
  const selectedIds = () => ids(get('getAllRows').filter((r) => r._.selected))
  const open = (gridId) =>
    store.dispatch('grid/fetchInitial', { gridId, fields })
  const add = (rows = [{}]) =>
    store.dispatch('grid/createNewRows', {
      view,
      table: { id: 1 },
      fields,
      rows,
      selectPrimaryCell: true,
    })
  const hold = () => {
    let release
    const held = new Promise((resolve) => (release = resolve))
    return [held, release]
  }
  const scrollTo = (scrollTop, action = 'fetchByScrollTop') => {
    store.dispatch('grid/visibleByScrollTop', scrollTop)
    store.dispatch(`grid/${action}`, { scrollTop, fields }).catch(() => {})
  }
  const settle = () => new Promise((resolve) => setTimeout(resolve, 150))
  const expectSavedRowsShown = () => {
    const start = get('getBufferStartIndex')
    expect(ids(get('getAllRows'))).toEqual(
      ids(savedRows.slice(start, get('getBufferEndIndex')))
    )
    expect(get('getCount')).toBe(savedRows.length)
  }

  beforeEach(async () => {
    vi.resetModules()
    const grid = (await import('@baserow/modules/database/store/view/grid'))
      .default
    testApp = new TestApp()
    view = { id: 1, type: 'grid', filters: [], sortings: [], group_bys: [] }
    savedRows = Array.from({ length: 430 }, (_, index) => row(index + 1))
    loading = saving = null
    loadStatus = 200
    const { mock } = testApp.mockServer
    mock.onGet('/database/views/grid/2/').reply(200, {
      count: 1,
      results: [row(5001)],
      field_options: {},
    })
    mock.onGet('/database/views/grid/1/').reply(async ({ params }) => {
      const offset = Number(params.get('offset') || 0)
      const matching = savedRows.filter(
        ({ field_1: value }) => !view.filters.length || value
      )
      const results = matching
        .slice(offset, offset + +params.get('limit'))
        .map((saved) => ({ ...saved }))
      const status = loadStatus
      await loading
      return [status, { count: matching.length, results, field_options: {} }]
    })
    mock.onPost('/database/rows/table/1/batch/').reply(async ({ data }) => {
      await saving
      const items = JSON.parse(data).items.map((values, index) => ({
        ...row(savedRows.length + index + 1),
        ...values,
      }))
      savedRows.push(...items)
      return [200, { items }]
    })
    const getters = { get: () => () => view }
    store = testApp.createStore({
      modules: { grid, view: { namespaced: true, getters } },
    })
    store.commit('grid/SET_WINDOW_HEIGHT', 600)
    await open(1)
  })

  afterEach(() => testApp.afterEach())

  test.each(['fetchByScrollTop', 'fetchByScrollTopDelayed'])(
    'a row added during %s is selected and sent at once and stays last',
    async (action) => {
      const [held, finishLoading] = hold()
      loading = held
      scrollTo(endOfGrid, action)
      await add()

      expect(savedRows).toHaveLength(431)
      const newRow = get('getAllRows').at(-1)
      expect([newRow.id, newRow._.selected]).toEqual([431, true])

      finishLoading()
      await settle()
      expectSavedRowsShown()
      expect(selectedIds()).toEqual([431])
    }
  )

  test('several rows added in two goes are each shown once', async () => {
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(endOfGrid)
    await Promise.all([add([{}, {}, {}]), add()])
    finishLoading()
    await settle()

    expect(savedRows).toHaveLength(434)
    expectSavedRowsShown()
  })

  test('rows scrolled to while a row is saved are shown', async () => {
    const [held, finishSaving] = hold()
    saving = held
    scrollTo(endOfGrid)
    await settle()
    const adding = add()
    await flushPromises()
    scrollTo(3000)
    await settle()
    finishSaving()
    await adding
    await settle()

    expect(ids(get('getRows'))).toContain(100)
    expectSavedRowsShown()
  })

  test('a cell selected and edited since then is left alone', async () => {
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(2500)
    await add()
    const cell = { rowId: 70, fieldId: 1, fields }
    await store.dispatch('grid/setSelectedCell', cell)
    store.commit('grid/UPDATE_ROW_IN_BUFFER', {
      row: { id: 70 },
      values: { field_1: 'Edited' },
    })
    finishLoading()
    await settle()

    expectSavedRowsShown()
    expect(selectedIds()).toEqual([70])
    expect(get('getRow')(70).field_1).toBe('Edited')
  })

  test('a selected new row stays last when a filter hides it', async () => {
    view.filters = [{ id: 1, field: 1, type: 'not_empty', value: '' }]
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(endOfGrid)
    await add()
    finishLoading()
    await settle()

    expectSavedRowsShown()
    expect(selectedIds()).toEqual([431])
  })

  test('rows are left out of a grid opened in the meantime', async () => {
    const [held, finishSaving] = hold()
    saving = held
    scrollTo(endOfGrid)
    const adding = add()
    await flushPromises()
    await open(2)
    finishSaving()
    await adding
    await settle()

    expect(savedRows).toHaveLength(431)
    expect(ids(get('getAllRows'))).toEqual([5001])
    expect(get('getCount')).toBe(1)
  })
})
