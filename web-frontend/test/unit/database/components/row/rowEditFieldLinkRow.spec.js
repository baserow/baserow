import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditFieldLinkRow from '@baserow/modules/database/components/row/RowEditFieldLinkRow'

describe('RowEditFieldLinkRow', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('opens, adds and unlinks linked rows with its buttons', async () => {
    await testApp.store.dispatch('workspace/forceCreate', { id: 1, users: [] })
    await testApp.store.dispatch('application/forceCreate', {
      id: 1,
      type: 'database',
      workspace: { id: 1 },
      tables: [{ id: 2 }],
    })
    const value = [{ id: 5, value: 'Kitchen' }]
    const showLinkedRow = vi.fn()
    const showRowPicker = vi.fn()
    const stub = (show) => ({ template: '<div />', methods: { show } })
    const wrapper = await testApp.mount(RowEditFieldLinkRow, {
      props: {
        workspaceId: 1,
        field: {
          id: 1,
          type: 'link_row',
          link_row_table_id: 2,
          link_row_multiple_relationships: true,
        },
        row: { id: 1, field_1: value },
        value,
        readOnly: false,
      },
      global: {
        mocks: {
          $t: (key, params) => [key, ...Object.values(params ?? {})].join(':'),
        },
        stubs: {
          ForeignRowEditModal: stub(showLinkedRow),
          SelectRowModal: stub(showRowPicker),
        },
      },
    })

    const linkedRow = wrapper.get('button.field-link-row__name')
    await linkedRow.trigger('click')
    await wrapper.get('button.add').trigger('click')
    await wrapper
      .get('button[aria-label="rowEditFieldLinkRow.removeLink:Kitchen"]')
      .trigger('click')

    expect(linkedRow.classes()).not.toContain('button')
    expect(showLinkedRow).toHaveBeenCalledWith(5)
    expect(showRowPicker).toHaveBeenCalled()
    expect(wrapper.emitted('update')[0][0]).toEqual([])
  })
})
