import { TestApp } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'
import { vi } from 'vitest'

const view = { id: 1, type: 'grid', filters: [], sortings: [], group_bys: [] }
const fields = [
  { id: 1, type: 'text', primary: true, _: { type: { type: 'text' } } },
]
const row = (id) => ({ id, order: `${id}.00`, field_1: `Row ${id}` })
const scrollTop = 430 * 33 - 600

describe('Adding rows at the end while the last rows of a grid load', () => {
  let testApp, store, savedRows, loading, loadStatus

  const open = (gridId) =>
    store.dispatch('grid/fetchInitial', { gridId, fields })
  const add = (rows) =>
    store.dispatch('grid/createNewRows', {
      view,
      table: { id: 1 },
      fields,
      rows,
      selectPrimaryCell: true,
    })
  const scrollToEnd = (action = 'fetchByScrollTop') => {
    let finishLoading
    loading = new Promise((resolve) => (finishLoading = resolve))
    store.dispatch('grid/visibleByScrollTop', scrollTop)
    store.dispatch(`grid/${action}`, { scrollTop, fields }).catch(() => {})
    return finishLoading
  }
  const settle = () => new Promise((resolve) => setTimeout(resolve, 150))
  const expectSavedRowsShown = () => {
    const start = store.getters['grid/getBufferStartIndex']
    const shown = store.getters['grid/getAllRows'].map(({ id }) => id)
    expect(shown).toEqual(savedRows.slice(start).map(({ id }) => id))
    expect(store.getters['grid/getCount']).toBe(savedRows.length)
  }

  beforeEach(async () => {
    vi.resetModules()
    const grid = (await import('@baserow/modules/database/store/view/grid'))
      .default
    testApp = new TestApp()
    savedRows = Array.from({ length: 430 }, (_, index) => row(index + 1))
    loading = null
    loadStatus = 200
    const { mock } = testApp.mockServer
    mock.onGet('/database/views/grid/2/').reply(200, {
      count: 1,
      results: [row(5001)],
      field_options: {},
    })
    mock.onGet('/database/views/grid/1/').reply(async ({ params }) => {
      const offset = Number(params.get('offset') || 0)
      const results = savedRows.slice(offset, offset + +params.get('limit'))
      const count = savedRows.length
      const status = loadStatus
      await loading
      return [status, { count, results, field_options: {} }]
    })
    mock.onPost('/database/rows/table/1/batch/').reply(({ data }) => {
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
    'a row added during %s stays last and selected',
    async (action) => {
      const finishLoading = scrollToEnd(action)
      const adding = add([{}])
      await flushPromises()
      finishLoading()
      await adding
      await settle()

      expectSavedRowsShown()
      const selected = store.getters['grid/getRows'].filter((r) => r._.selected)
      expect(selected.map(({ id }) => id)).toEqual([431])
    }
  )

  test('several rows added in two goes are each shown once', async () => {
    const finishLoading = scrollToEnd()
    const adding = [add([{}, {}, {}]), add([{}])]
    await flushPromises()
    finishLoading()
    await Promise.all(adding)
    await settle()

    expect(savedRows).toHaveLength(434)
    expectSavedRowsShown()
  })

  test('rows are added when the last rows fail to load', async () => {
    loadStatus = 500
    const finishLoading = scrollToEnd()
    const adding = add([{}])
    await flushPromises()
    loadStatus = 200
    finishLoading()
    await adding

    expect(savedRows).toHaveLength(431)
  })

  test('rows are left out of a grid opened in the meantime', async () => {
    const finishLoading = scrollToEnd()
    const adding = [add([{}]), add([{}])]
    await flushPromises()
    await open(2)
    finishLoading()
    await Promise.all(adding)

    const views = testApp.mock.history.post.map(({ params }) => params.view)
    expect(views).toEqual([1, 1])
    expect(store.getters['grid/getAllRows'].map(({ id }) => id)).toEqual([5001])
    expect(store.getters['grid/getCount']).toBe(1)
  })
})
