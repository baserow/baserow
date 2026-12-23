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

  const openModal = async (props = {}, rowId = row.id) => {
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
        stubs: { RowEditModalFieldsList: true, RowEditModalSidebar: true },
      },
    })
    wrapper.vm.show(rowId)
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

  test('moves between rows with its buttons, keeping the focus on the pressed one unless the user moved it while loading', async () => {
    const rows = [row, { id: 2, _: {} }, { id: 3, _: {} }]
    const wrapper = await openModal({ rows, enableNavigation: true }, 2)
    const nextRowButton = () =>
      wrapper.get('button[aria-label="rowEditModal.nextRow"]')
    const loadNextRow = async (whileLoading = () => {}) => {
      testApp.store.commit('rowModalNavigation/SET_LOADING', true)
      await flushPromises()
      whileLoading()
      testApp.store.commit('rowModalNavigation/SET_LOADING', false)
      await flushPromises()
    }
    const field = document.createElement('input')
    document.body.appendChild(field)

    await wrapper
      .get('button[aria-label="rowEditModal.previousRow"]')
      .trigger('click')
    await nextRowButton().trigger('click')
    nextRowButton().element.focus()
    await loadNextRow()
    const focusedAfterLoad = document.activeElement
    const nextRowButtonAfterLoad = nextRowButton().element
    await loadNextRow(() => field.focus())
    const focusedAfterUserMoved = document.activeElement
    field.remove()

    expect(wrapper.emitted('navigate-previous')).toEqual([[rows[0]]])
    expect(wrapper.emitted('navigate-next')).toEqual([[rows[2]]])
    expect(focusedAfterLoad).toBe(nextRowButtonAfterLoad)
    expect(focusedAfterUserMoved).toBe(field)
  })

  test.each([
    ['visibleFields', { type: 'phone_number' }],
    ['hiddenFields', { type: 'phone_number' }],
    [
      'hiddenFields',
      {
        type: 'number',
        number_decimal_places: 0,
        number_negative: false,
        number_separator: '',
        number_prefix: '',
        number_suffix: '',
      },
    ],
  ])(
    'keeps what is typed in a field of the %s with its own row when moving to another row',
    async (fieldsProp, fieldValues) => {
      const field = populateField(
        { id: 1, name: 'Amount', ...fieldValues },
        testApp.$registry
      )
      const rows = [
        { id: 1, _: {}, field_1: '1' },
        { id: 2, _: {}, field_1: '2' },
        { id: 3, _: {}, field_1: '3' },
      ]
      const wrapper = await testApp.mount(RowEditModal, {
        props: {
          database,
          table,
          view,
          allFieldsInTable: [field],
          visibleFields: [],
          [fieldsProp]: [field],
          showHiddenFields: true,
          rows,
          readOnly: false,
          canModifyFields: false,
        },
        global: { stubs: { RowEditModalSidebar: true, Teleport: false } },
        attachTo: document.body,
      })
      const focusedAfterShow = []
      const openWithFocusedField = async (rowId) => {
        wrapper.vm.show(rowId)
        await flushPromises()
        focusedAfterShow.push(document.activeElement)
        const input = wrapper
          .getComponent({ name: 'RowEditModalField' })
          .get('input')
        input.element.focus()
        return input
      }

      await openWithFocusedField(1)
      const input = await openWithFocusedField(2)
      await input.setValue('25')
      const lastInput = await openWithFocusedField(3)
      lastInput.element.blur()
      await flushPromises()
      const tooLongInput = await openWithFocusedField(3)
      await tooLongInput.setValue('9'.repeat(101))
      const nextInput = await openWithFocusedField(1)

      const changes = wrapper
        .emitted('update')
        .map(([{ row, value }]) => [row, String(value)])
        .filter(([row, value]) => value !== row.field_1)
      expect(changes).toEqual([[rows[1], '25']])
      expect(nextInput.element.value).toBe('1')
      expect(focusedAfterShow[1]).toBe(wrapper.vm.getTeleportedElement())
      wrapper.unmount()
    }
  )

  test('saves what is typed in a linked row and takes the focus back when moving to another row closes it', async () => {
    await testApp.store.dispatch('workspace/forceCreate', { id: 1, users: [] })
    await testApp.store.dispatch('application/forceCreate', {
      id: 1,
      type: 'database',
      workspace: { id: 1 },
      tables: [{ id: 2 }],
    })
    const kitchen = { id: 7, value: 'Kitchen' }
    const link = populateField(
      { id: 1, name: 'Team', type: 'link_row', link_row_table_id: 2 },
      testApp.$registry
    )
    const save = vi.fn()
    const ForeignRowEditModal = {
      data: () => ({ open: false }),
      methods: {
        async show() {
          this.open = true
        },
        getTeleportedElement() {
          return this.$refs.dialog
        },
        save,
      },
      template:
        '<Teleport to="body"><div v-if="open" ref="dialog"><input class="linked-row-name" @blur="save($event.target.value)" /></div></Teleport>',
    }
    const wrapper = await testApp.mount(RowEditModal, {
      props: {
        database,
        table,
        view,
        allFieldsInTable: [link],
        visibleFields: [link],
        rows: [
          { id: 1, _: {}, field_1: [kitchen] },
          { id: 2, _: {}, field_1: [kitchen] },
        ],
        readOnly: false,
        canModifyFields: false,
      },
      global: {
        stubs: {
          RowEditModalSidebar: true,
          Teleport: false,
          SelectRowModal: true,
          ForeignRowEditModal,
        },
      },
      attachTo: document.body,
    })
    wrapper.vm.show(1)
    await flushPromises()
    const field = wrapper.getComponent({ name: 'RowEditModalField' })
    await field.get('.field-link-row__name').trigger('click')
    await flushPromises()
    const input = document.querySelector('.linked-row-name')
    input.focus()
    input.value = 'Kitchen 2'

    wrapper.vm.show(2)
    await flushPromises()

    expect(save.mock.calls).toEqual([['Kitchen 2']])
    expect(document.activeElement).toBe(wrapper.vm.getTeleportedElement())
    wrapper.unmount()
  })

  test('stays open when its row leaves the view buffer', async () => {
    const wrapper = await openModal()

    await wrapper.setProps({ rows: [] })
    await flushPromises()

    expect(wrapper.emitted('hidden')).toBeUndefined()
  })
})
