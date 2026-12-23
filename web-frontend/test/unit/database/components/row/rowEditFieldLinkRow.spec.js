import { flushPromises } from '@vue/test-utils'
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

  const mountField = async (modals, props = {}) => {
    await testApp.store.dispatch('workspace/forceCreate', { id: 1, users: [] })
    await testApp.store.dispatch('application/forceCreate', {
      id: 1,
      type: 'database',
      workspace: { id: 1 },
      tables: [{ id: 2 }],
    })
    const value = [{ id: 5, value: 'Kitchen' }]
    return await testApp.mount(RowEditFieldLinkRow, {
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
        ...props,
      },
      global: {
        mocks: {
          $t: (key, params) => [key, ...Object.values(params ?? {})].join(':'),
        },
        stubs: modals,
      },
      attachTo: document.body,
    })
  }

  const modalStub = (show) => ({
    template: '<div><button class="inside" /></div>',
    emits: ['hidden'],
    methods: {
      show,
      getTeleportedElement() {
        return this.$el
      },
    },
  })

  test('opens, adds and unlinks linked rows with its buttons', async () => {
    const showLinkedRow = vi.fn()
    const showRowPicker = vi.fn()
    const wrapper = await mountField({
      ForeignRowEditModal: modalStub(showLinkedRow),
      SelectRowModal: modalStub(showRowPicker),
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

  test.each([
    ['linked row', 'button.field-link-row__name', 'ForeignRowEditModal'],
    ['row picker', 'button.add', 'SelectRowModal'],
  ])(
    'keeps the focus in the opened %s, and returns it when that closes',
    async (_, openerSelector, name) => {
      const modals = {
        ForeignRowEditModal: modalStub(() => {}),
        SelectRowModal: modalStub(() => {}),
      }
      const wrapper = await mountField(modals)
      const opener = wrapper.get(openerSelector)
      opener.element.focus()
      await opener.trigger('click')
      await flushPromises()
      const modal = wrapper.findComponent(modals[name])
      const focusedAfterOpening = document.activeElement
      modal.vm.$emit('hidden')
      await new Promise((resolve) => setTimeout(resolve))
      await flushPromises()

      expect(focusedAfterOpening).toBe(modal.element)
      expect(document.activeElement).toBe(opener.element)
      wrapper.unmount()
    }
  )

  test('a linked row that fails to open keeps the focus on its name', async () => {
    const error = Object.assign(new Error(), { handler: { notifyIf() {} } })
    const wrapper = await mountField({
      ForeignRowEditModal: modalStub(() => Promise.reject(error)),
      SelectRowModal: modalStub(() => {}),
    })
    const opener = wrapper.get('button.field-link-row__name')
    opener.element.focus()
    await opener.trigger('click')
    await flushPromises()

    expect(wrapper.find('.field-link-row__loading').exists()).toBe(false)
    expect(document.activeElement).toBe(opener.element)
    wrapper.unmount()
  })
})
