import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditModal from '@baserow/modules/database/components/row/RowEditModal'
import Modal from '@baserow/modules/core/components/Modal'
import { populateField } from '@baserow/modules/database/store/field'

describe('RowEditModal', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const database = { id: 1, workspace: { id: 1 } }
  const table = { id: 1 }
  const view = { id: 1, ownership_type: 'collaborative' }
  const row = { id: 1, _: {} }

  const openModal = async ({ props, stubs, config } = {}) => {
    const wrapper = await testApp.mount(RowEditModal, {
      props: {
        database,
        table,
        view,
        allFieldsInTable: [],
        visibleFields: [],
        rows: [row],
        readOnly: true,
        ...props,
      },
      global: {
        config,
        stubs: {
          RowEditModalFieldsList: true,
          RowEditModalSidebar: true,
          ...stubs,
        },
      },
    })
    wrapper.vm.show(row.id)
    await flushPromises()
    return wrapper
  }

  test('closes when the backend hides its row', async () => {
    const wrapper = await openModal()

    await testApp.store.dispatch('rowModal/rowsHiddenByBackend', {
      tableId: table.id,
      rowIds: [row.id],
    })
    await flushPromises()

    expect(wrapper.emitted('hidden')).toEqual([[{ row }]])
  })

  test('closes the modals opened on top of it first when the backend hides its row', async () => {
    const wrapper = await openModal()
    const rootModal = wrapper.vm.getRootModal()
    const openChildModal = async (parentModal) => {
      const child = await testApp.mount(Modal, {
        global: {
          provide: {
            registerChild: parentModal.registerChild,
            unregisterChild: parentModal.unregisterChild,
          },
        },
      })
      child.vm.show()
      return child
    }
    const child = await openChildModal(rootModal)
    const grandchild = await openChildModal(child.vm)
    // A modal only flips `open` after a timeout, so the closes cascade over timers.
    const waitForModalsToClose = async () => {
      for (let i = 0; i < 3; i++) {
        await new Promise((resolve) => setTimeout(resolve))
        await flushPromises()
      }
    }

    await testApp.store.dispatch('rowModal/rowsHiddenByBackend', {
      tableId: table.id,
      rowIds: [row.id],
    })
    await waitForModalsToClose()

    expect(grandchild.emitted('hidden')).toEqual([[]])
    expect(child.emitted('hidden')).toEqual([[]])
    expect(wrapper.emitted('hidden')).toEqual([[{ row }]])
  })

  test('stays open when another row is hidden', async () => {
    const wrapper = await openModal()

    await testApp.store.dispatch('rowModal/rowsHiddenByBackend', {
      tableId: table.id,
      rowIds: [2],
    })
    await flushPromises()

    expect(wrapper.emitted('hidden')).toBeUndefined()
  })

  test('stays open when its row leaves the view buffer', async () => {
    const wrapper = await openModal()

    await wrapper.setProps({ rows: [] })
    await flushPromises()

    expect(wrapper.emitted('hidden')).toBeUndefined()
  })

  test('closes in a table with a file primary field and a link to another table', async () => {
    const { store } = testApp
    await store.dispatch('workspace/forceCreate', { id: 1, users: [] })
    await store.dispatch('application/forceCreate', {
      id: 1,
      type: 'database',
      workspace: { id: 1 },
      tables: [table, { id: 2 }],
    })
    const fields = [
      { id: 1, name: 'Document', type: 'file', primary: true },
      { id: 2, name: 'Client', type: 'link_row', link_row_table_id: 2 },
    ].map((field) => populateField(field, testApp.getRegistry()))
    const invoice = {
      ...row,
      field_1: [
        {
          name: 'a1.txt',
          visible_name: 'March invoice.txt',
          url: 'http://localhost/a1.txt',
        },
      ],
      field_2: [],
    }
    const errorHandler = vi.fn()
    const wrapper = await openModal({
      config: { errorHandler },
      props: {
        allFieldsInTable: fields,
        visibleFields: fields,
        rows: [invoice],
        readOnly: false,
      },
      stubs: { RowEditModalFieldsList: false, FieldContext: true },
    })
    const title = () => document.querySelector('.row-modal__title')
    expect(title().textContent).toContain('March invoice.txt')

    document.querySelector('.modal__close').click()

    await vi.waitFor(() => expect(title()).toBeNull())
    expect(errorHandler).not.toHaveBeenCalled()
    expect(wrapper.emitted('hidden')).toEqual([[{ row: invoice }]])
  })
})
