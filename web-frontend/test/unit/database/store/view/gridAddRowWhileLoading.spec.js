import { TestApp } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'
import { vi } from 'vitest'

const fields = [
  { id: 1, type: 'text', primary: true, _: { type: { type: 'text' } } },
]
const row = (id) => ({ id, order: `${id}.00`, field_1: `Row ${id}` })
const endOfGrid = 430 * 33 - 900

describe('Adding rows at the end while the rows of a grid load', () => {
  let testApp, store, view, savedRows, loading, saving

  const get = (name) => store.getters[`grid/${name}`]
  const ids = (rows) => rows.map(({ id }) => id)
  const selectedIds = () => ids(get('getAllRows').filter((r) => r._.selected))
  const open = () => store.dispatch('grid/fetchInitial', { gridId: 1, fields })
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
  const scrollTo = (scrollTop) => {
    store.dispatch('grid/visibleByScrollTop', scrollTop)
    store.dispatch('grid/fetchByScrollTop', { scrollTop, fields })
  }
  const settle = () => new Promise((resolve) => setTimeout(resolve, 150))
  const shownIds = () => ids(get('getRows'))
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
    const { mock } = testApp.mockServer
    mock.onGet('/database/views/grid/1/').reply(async ({ params }) => {
      const offset = Number(params.get('offset') || 0)
      const matching = savedRows.filter(
        ({ field_1: value }) => !view.filters.length || value
      )
      const results = matching
        .slice(offset, offset + +params.get('limit'))
        .map((saved) => ({ ...saved }))
      await loading
      const count = params.get('exclude_count') ? undefined : matching.length
      return [200, { count, results, field_options: {} }]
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
    await store.dispatch('grid/setWindowHeight', 900)
    await open()
  })

  afterEach(() => testApp.afterEach())

  test.each([0, 20, 80, 200])(
    'the new row is shown at once and stays when the user came from row %i',
    async (firstVisibleRow) => {
      scrollTo(firstVisibleRow * 33)
      await settle()
      const [held, finishLoading] = hold()
      loading = held
      scrollTo(endOfGrid)
      await add()

      expect(shownIds()).toEqual([431])
      expect(get('getRowsTop')).toBe(430 * 33)
      expect(selectedIds()).toEqual([431])

      finishLoading()
      await settle()
      expectSavedRowsShown()
      expect(shownIds()).toEqual(expect.arrayContaining([410, 431]))
      expect(selectedIds()).toEqual([431])
    }
  )

  test('a row added before the last rows are asked for is shown at once', async () => {
    store.dispatch('grid/fetchByScrollTopDelayed', {
      scrollTop: endOfGrid,
      fields,
    })
    const [held, finishLoading] = hold()
    loading = held
    await add()

    expect(shownIds()).toEqual([431])
    finishLoading()
    await settle()
    expectSavedRowsShown()
    expect(selectedIds()).toEqual([431])
  })

  test('several rows added in two goes are each shown once', async () => {
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(endOfGrid)
    await Promise.all([add([{}, {}, {}]), add()])
    finishLoading()
    await settle()

    expect(savedRows).toHaveLength(434)
    expectSavedRowsShown()
    expect(shownIds()).toEqual(expect.arrayContaining([410, 431]))
  })

  test('the rows above are shown when the new row could not be saved', async () => {
    testApp.dontFailOnErrorResponses()
    testApp.mockServer.mock.onPost('/database/rows/table/1/batch/').reply(500)
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(endOfGrid)
    await expect(add()).rejects.toThrow()
    finishLoading()
    await settle()

    expectSavedRowsShown()
    expect(shownIds()).toEqual(expect.arrayContaining([410, 430]))
  })

  test('rows further up are shown while a new row is being saved', async () => {
    scrollTo(endOfGrid)
    await settle()
    const [held, finishSaving] = hold()
    saving = held
    const adding = add()
    await flushPromises()
    scrollTo(100 * 33)
    await settle()

    expect(shownIds()).toContain(105)
    finishSaving()
    await adding
    await settle()
    expect(shownIds()).toContain(105)
    expectSavedRowsShown()
  })

  test('a new row that sorts in the middle stays last and selected', async () => {
    view.sortings = [{ id: 1, field: 1, order: 'ASC', type: 'default' }]
    savedRows.forEach((saved) => {
      saved.field_1 = `Row ${String(saved.id).padStart(4, '0')}`
    })
    await open()
    const [held, finishLoading] = hold()
    loading = held
    scrollTo(endOfGrid)
    await add([{ field_1: 'Row 0200x' }])
    savedRows.sort((a, b) => (a.field_1 < b.field_1 ? -1 : 1))
    finishLoading()
    await settle()

    expect(get('getAllRows').at(-1).id).toBe(431)
    expect(selectedIds()).toEqual([431])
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
})
