import { TestApp } from '@baserow/test/helpers/testApp'
import Table from '@baserow/modules/database/components/table/Table'
import { getFilters, getOrderBy } from '@baserow/modules/database/utils/view'
import { vi } from 'vitest'

describe('Table ad hoc entries on a field that stops being listed', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  test('drops them and reloads the rows', async () => {
    const refresh = vi.spyOn(Table.methods, 'refresh').mockResolvedValue()
    const name = { id: 1, name: 'Name', type: 'text', primary: true }
    const salary = { id: 2, name: 'Salary', type: 'number' }
    const view = {
      id: 1,
      type: 'grid',
      ownership_type: 'collaborative',
      filter_type: 'AND',
      filters_disabled: false,
      filters: [{ id: 'a', field: 2, type: 'equal', value: '1', group: null }],
      filter_groups: [],
      sortings: [
        { id: 'b', field: 1, order: 'ASC', type: 'default' },
        { id: 'c', field: 2, order: 'ASC', type: 'default' },
      ],
      group_bys: [{ id: 'd', field: 2, order: 'ASC', type: 'default' }],
      _: { type: testApp.store.$registry.get('view', 'grid').serialize() },
    }

    const wrapper = await testApp.mount(Table, {
      props: {
        database: { id: 1, workspace: { id: 1 } },
        table: { id: 1 },
        fields: [name, salary],
        view,
        tableLoading: true,
        readOnly: true,
      },
    })
    await wrapper.setProps({ fields: [name] })

    expect(getOrderBy(view, true)).toBe('field_1')
    expect(getFilters(view, true).filters[0]).not.toContain('"field":2')
    expect(view.group_bys).toEqual([])
    expect(refresh).toHaveBeenCalledTimes(1)
  })
})
