import { TestApp } from '@baserow/test/helpers/testApp'
import ViewSortContext from '@baserow/modules/database/components/view/ViewSortContext'
import ViewGroupByContext from '@baserow/modules/database/components/view/ViewGroupByContext'

describe('sort and group by menus with an entry on a field not listed', () => {
  let testApp = null

  const database = { id: 1, workspace: { id: 1 } }
  const fields = [{ id: 1, name: 'Name', type: 'text', primary: true }]
  const entry = {
    id: 10,
    field: 2,
    order: 'ASC',
    type: 'default',
    width: 200,
    _: { loading: false },
  }
  const view = {
    id: 1,
    type: 'grid',
    ownership_type: 'collaborative',
    sortings: [entry],
    group_bys: [entry],
    group_by_layout: 'section',
  }

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    ['sort', ViewSortContext, { disableSort: false }, '.sortings__remove'],
    [
      'group by',
      ViewGroupByContext,
      { disableGroupBy: false },
      '.group-bys__remove',
    ],
  ])(
    '%s menu keeps the entry removable',
    async (_, component, disableProp, removeSelector) => {
      const wrapper = await testApp.mount(component, {
        props: { database, view, fields, readOnly: true, ...disableProp },
      })
      await wrapper.vm.show(document.body)
      await wrapper.vm.$nextTick()

      expect(document.body.querySelectorAll(removeSelector)).toHaveLength(1)
    }
  )
})
