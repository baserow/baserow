import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditModal from '@baserow/modules/database/components/row/RowEditModal'
import Modal from '@baserow/modules/core/components/Modal'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor'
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

  async function openEditableRow(fieldOptions, value) {
    const field = populateField(
      { id: 1, ...fieldOptions },
      testApp.getRegistry()
    )
    const editedRow = { ...row, field_1: value }
    const wrapper = await testApp.mount(RowEditModal, {
      props: {
        database,
        table,
        view,
        allFieldsInTable: [field],
        visibleFields: [field],
        rows: [editedRow],
        readOnly: false,
      },
      global: { stubs: { Teleport: false, RowEditModalSidebar: true } },
    })
    wrapper.vm.show(row.id)
    await flushPromises()
    return { wrapper, field, editedRow }
  }

  test('Escape saves the focused rich text field before closing the row', async () => {
    const { wrapper, field, editedRow } = await openEditableRow(
      { type: 'long_text', name: 'Notes', long_text_enable_rich_text: true },
      'Previous'
    )
    const editor = wrapper.getComponent(RichTextEditor)
    const input = testApp.body.get('.field-rich-text .tiptap')
    input.element.focus()
    editor.vm.editor.commands.setContent('<p><strong>Edited</strong></p>')
    await input.trigger('keydown', { key: 'Escape', keyCode: 27 })

    expect(wrapper.emitted('hidden')).toHaveLength(1)
    expect(wrapper.emitted('update')).toEqual([
      [
        {
          table,
          row: editedRow,
          field,
          oldValue: 'Previous',
          value: '**Edited**',
        },
      ],
    ])
  })

  test.each([
    ['64', '64'],
    ['', null],
    ['1a2', undefined],
    ['42.00', undefined],
  ])(
    'Escape closes the row with number draft "%s"',
    async (draft, expected) => {
      const { wrapper } = await openEditableRow(
        { type: 'number', name: 'Budget', number_decimal_places: 2 },
        '42.00'
      )
      const input = testApp.body.get('.row-modal__field-item input')
      input.element.focus()
      await input.setValue(draft)
      await input.trigger('keydown', { key: 'Escape' })

      expect(wrapper.emitted('hidden')).toHaveLength(1)
      const updates = wrapper.emitted('update')
      if (expected === undefined) {
        expect(updates).toBeUndefined()
      } else {
        expect(updates).toHaveLength(1)
        const value = updates[0][0].value
        expect(value === null ? null : value.toString()).toBe(expected)
      }
    }
  )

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
