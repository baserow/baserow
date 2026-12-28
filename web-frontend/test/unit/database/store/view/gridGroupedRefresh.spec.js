import { vi } from 'vitest'
import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import { RefreshCancelledError } from '@baserow/modules/core/errors'
import gridStore, {
  populateRow,
} from '@baserow/modules/database/store/view/grid'
import { pathKey } from '@baserow/modules/database/utils/gridGroupByRender'

describe('Grouped grid refresh during row changes', () => {
  const fields = [
    { id: 1, name: 'Name', type: 'text', primary: true },
    { id: 2, name: 'Team', type: 'text' },
  ]
  const view = {
    id: 1,
    table_id: 1,
    group_bys: [{ field: 2, order: 'ASC', type: 'default' }],
    filters: [],
    filter_groups: [],
    filter_type: 'AND',
    sortings: [],
  }
  const table = { id: 1 }
  const path = { field_2: 'A' }
  const batch = '/database/rows/table/1/batch/'
  const selection = {
    table,
    view,
    allVisibleFields: fields,
    allFieldsInTable: fields,
    getScrollTop: () => 0,
  }
  let app, store, mock, rows, count, firstCount, countQuery, announce

  beforeEach(() => {
    app = new TestApp()
    mock = app.mockServer.mock
    announce = vi.spyOn(app.nuxtApp.$announcer, 'announce')
    rows = [1, 2].map((id) => ({
      id,
      order: String(id),
      field_1: 'Original',
      field_2: 'A',
    }))
    store = app.createStore({
      modules: {
        grid: {
          ...gridStore,
          actions: {
            ...gridStore.actions,
            fetchByScrollTopDelayed: vi.fn(),
            fetchGroupByRowsByScrollTop: vi.fn(),
            fetchAllFieldAggregationData: vi.fn(),
          },
        },
      },
    })
    const state = Object.assign(gridStore.state(), {
      lastGridId: view.id,
      activeGroupBys: view.group_bys,
      count: 45,
      rowHeight: 33,
      windowHeight: 330,
      fieldOptions: { 1: { hidden: false }, 2: { hidden: false } },
    })
    state.groupBy.treeNodes = [{ path, depth: 0, row_count: rows.length }]
    store.replaceState({ ...store.state, grid: state })
    store.commit('grid/SET_GROUP_BY_SECTION_ROWS', {
      sectionKey: pathKey(path, [fields[1]]),
      rows: rows.map((row) => populateRow({ ...row })),
      startPosition: 0,
    })

    // A filter excludes one row. Only part of the group tree is available,
    // so neither the rows nor the loaded groups provide the filtered total.
    count = 44
    mock.onGet('/database/views/grid/1/group-by-data/').reply(() => [
      200,
      {
        aggregations: { field_1: count },
        pages: [
          {
            parent: {},
            offset: 0,
            limit: 1,
            group_count: 43,
            groups: [
              {
                path,
                depth: 0,
                row_count: rows.length,
                sibling_index: 0,
                row_offset: 0,
              },
            ],
          },
        ],
      },
    ])
    firstCount = Promise.withResolvers()
    countQuery = vi
      .fn(() => [200, { count }])
      .mockImplementationOnce(() => firstCount.promise)
    mock
      .onGet('/database/views/grid/1/')
      .reply(({ params }) =>
        params.has('count')
          ? countQuery()
          : [200, { results: rows.map((r) => ({ ...r })) }]
      )
  })

  afterEach(async () => {
    announce.mockRestore()
    await app.afterEach()
  })

  function holdSave() {
    const patch = Promise.withResolvers()
    mock.onPatch(batch).replyOnce(() => patch.promise)
    return {
      confirm() {
        rows[0].field_1 = 'Saved'
        patch.resolve([
          200,
          { items: [rows[0]], metadata: { updated_field_ids: [1] } },
        ])
      },
      fail() {
        patch.resolve([400, { error: 'ERROR_INVALID_VALUE' }])
      },
    }
  }

  const row = () => store.getters['grid/getRow'](1)
  const values = () => store.getters['grid/getAllRows'].map((r) => r.field_1)
  const refresh = () => store.dispatch('grid/refresh', { view, fields })
  const update = () =>
    store.dispatch('grid/updateRowValue', {
      table,
      view,
      fields,
      field: fields[0],
      row: row(),
      value: 'Saved',
      oldValue: 'Original',
    })
  const realtime = (value) =>
    store.dispatch('grid/updatedExistingRow', {
      view,
      fields,
      row: row(),
      values: { field_1: value },
    })

  test.each(['paste', 'clear'])(
    'keeps a multi-cell %s across a late count',
    async (action) => {
      const pending = refresh()
      await flushPromises()
      expect(countQuery).toHaveBeenCalledOnce()
      mock.onPatch(batch).reply(({ data }) => {
        const { items } = JSON.parse(data)
        rows = rows.map((r) => ({
          ...r,
          ...items.find((item) => item.id === r.id),
        }))
        return [200, { items: rows, metadata: { updated_field_ids: [1] } }]
      })
      await store.dispatch('grid/setMultipleSelect', {
        rowHeadIndex: 0,
        rowTailIndex: 1,
        fieldHeadIndex: 0,
        fieldTailIndex: 0,
      })
      if (action === 'paste') {
        await store.dispatch('grid/updateDataIntoCells', {
          ...selection,
          textData: [['First'], ['Second']],
        })
      } else {
        await store.dispatch(
          'grid/clearValuesFromMultipleCellSelection',
          selection
        )
      }
      const expected = action === 'paste' ? ['First', 'Second'] : ['', '']
      expect(values()).toEqual(expected)
      firstCount.resolve([200, { count: 44 }])
      await pending
      expect(values()).toEqual(expected)
      expect(store.getters['grid/getCount']).toBe(44)
      expect(mock.history.patch).toHaveLength(1)
      expect(announce).not.toHaveBeenCalled()
      expect(countQuery).toHaveBeenCalledTimes(2)
    }
  )

  test('keeps realtime updates and does not restore a deleted row', async () => {
    const pending = refresh()
    await flushPromises()
    rows[0].field_1 = 'Changed'
    await realtime('Changed')
    await store.dispatch('grid/deletedExistingRow', {
      view,
      fields,
      row: store.getters['grid/getRow'](2),
    })
    rows.pop()
    count = 43
    expect(values()).toEqual(['Changed'])
    firstCount.resolve([200, { count: 44 }])
    await pending
    expect(values()).toEqual(['Changed'])
    expect(store.getters['grid/getCount']).toBe(43)
    expect(store.state.grid.fieldAggregationData[1].value).toBe(43)
    expect(announce).not.toHaveBeenCalled()
    expect(countQuery).toHaveBeenCalledTimes(2)
  })

  test('waits for an optimistic edit before returning the final result', async () => {
    const patch = holdSave()
    const result = vi.fn()
    const pending = refresh().then(() => result(store.getters['grid/getCount']))
    await flushPromises()
    const saving = update()
    await flushPromises()
    firstCount.resolve([200, { count: 44 }])
    await flushPromises()
    expect(result).not.toHaveBeenCalled()
    expect(announce).not.toHaveBeenCalled()
    expect(row().field_1).toBe('Saved')
    patch.confirm()
    await Promise.all([saving, pending])
    expect(row().field_1).toBe('Saved')
    expect(result).toHaveBeenCalledExactlyOnceWith(44)
    expect(announce).toHaveBeenCalledExactlyOnceWith('rowEditModal.saved')
    expect(countQuery).toHaveBeenCalledTimes(2)
  })

  test('a paste queued behind a save finishes before the single retry', async () => {
    const patch = holdSave()
    mock.onPatch(batch).reply(() => {
      rows[1].field_1 = 'Pasted'
      return [200, { items: rows, metadata: { updated_field_ids: [1] } }]
    })
    const pending = refresh()
    await flushPromises()
    const saving = update()
    await flushPromises()
    const pasting = store.dispatch('grid/updateDataIntoCells', {
      ...selection,
      rowIndex: 0,
      fieldIndex: 0,
      textData: [['Saved'], ['Pasted']],
    })
    firstCount.resolve([200, { count: 44 }])
    await flushPromises()
    expect(mock.history.patch).toHaveLength(1)
    expect(countQuery).toHaveBeenCalledOnce()
    patch.confirm()
    await Promise.all([saving, pasting, pending])
    expect(values()).toEqual(['Saved', 'Pasted'])
    expect(mock.history.patch).toHaveLength(2)
    expect(countQuery).toHaveBeenCalledTimes(2)
    expect(announce).toHaveBeenCalledExactlyOnceWith('rowEditModal.saved')
  })

  test('a failed save rolls back before the replacement refresh and stays silent', async () => {
    const patch = holdSave()
    const saving = update()
    await flushPromises()
    const pending = refresh()
    await flushPromises()
    firstCount.resolve([200, { count: 44 }])
    await flushPromises()
    expect(row().field_1).toBe('Saved')
    patch.fail()
    await expect(saving).rejects.toBeDefined()
    await pending
    expect(row().field_1).toBe('Original')
    expect(announce).not.toHaveBeenCalled()
    expect(countQuery).toHaveBeenCalledTimes(2)
  })

  test('another change during the retry cannot start a refresh loop or publish a stale result', async () => {
    const pending = refresh()
    await flushPromises()
    await realtime('Edited')
    countQuery.mockImplementationOnce(async () => {
      await realtime('Newer')
      return [200, { count: 44 }]
    })
    firstCount.resolve([200, { count: 44 }])
    await expect(pending).rejects.toBeInstanceOf(RefreshCancelledError)
    expect(countQuery).toHaveBeenCalledTimes(2)
    expect(row().field_1).toBe('Newer')
    expect(announce).not.toHaveBeenCalled()

    rows[0].field_1 = 'Newer'
    await refresh()
    expect(countQuery).toHaveBeenCalledTimes(3)
    expect(row().field_1).toBe('Newer')
    expect(store.getters['grid/getCount']).toBe(44)
  })

  test('a refresh superseded while waiting for a save cannot restart itself', async () => {
    const patch = holdSave()
    const pending = refresh()
    await flushPromises()
    const saving = update()
    await flushPromises()
    firstCount.resolve([200, { count: 44 }])
    await flushPromises()
    await store.dispatch('grid/abortRefresh')
    patch.confirm()
    await expect(pending).rejects.toBeInstanceOf(RefreshCancelledError)
    await saving
    expect(row().field_1).toBe('Saved')
    expect(countQuery).toHaveBeenCalledOnce()
  })

  test('a superseded count cannot complete a newer search', async () => {
    const pending = refresh()
    await flushPromises()
    await store.dispatch('grid/abortRefresh')
    firstCount.resolve([200, { count: 44 }])
    await expect(pending).rejects.toBeInstanceOf(RefreshCancelledError)
    expect(store.getters['grid/getCount']).toBe(45)
    expect(store.state.grid.fieldAggregationData).toEqual({})
    expect(countQuery).toHaveBeenCalledOnce()
  })
})
