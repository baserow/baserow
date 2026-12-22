import { TestApp } from '@baserow/test/helpers/testApp'
import ViewFilterTypeLinkRow from '@baserow/modules/database/components/view/ViewFilterTypeLinkRow.vue'

describe('ViewFilterTypeLinkRow', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(() => testApp.afterEach())

  const filter = { field: 4, type: 'link_row_has', value: '' }

  async function mountFilter(props = {}) {
    return await testApp.mount(ViewFilterTypeLinkRow, {
      props: {
        filter,
        fields: [{ id: 4, link_row_table_id: 10 }],
        disabled: false,
        readOnly: false,
        ariaLabel: 'Destination has',
        ...props,
      },
      global: {
        stubs: {
          SelectRowModal: {
            template: '<div class="picker" />',
            methods: { show() {} },
          },
          PaginatedDropdown: true,
        },
      },
    })
  }

  test('the named button opens its sibling picker and exposes the selected row', async () => {
    const wrapper = await mountFilter()
    const button = wrapper.get('button')
    expect(button.attributes('type')).toBe('button')
    expect(button.attributes('aria-haspopup')).toBe('dialog')
    expect(button.attributes('aria-label')).toBe(
      'Destination has viewFilterTypeLinkRow.choose'
    )
    expect(button.find('.picker').exists()).toBe(false)
    const show = vi.spyOn(wrapper.vm.$refs.selectModal, 'show')
    await button.trigger('click')
    expect(show).toHaveBeenCalledTimes(1)
    await wrapper.setProps({
      filter: {
        ...filter,
        value: '42',
        preload_values: { display_name: 'London' },
      },
    })
    expect(button.text()).toBe('London')
    expect(button.attributes('aria-label')).toBe('Destination has London')
    await wrapper.setProps({ disabled: true })
    expect(button.element.disabled).toBe(true)
    expect(wrapper.find('.picker').exists()).toBe(false)
    await button.trigger('click')
    expect(show).toHaveBeenCalledTimes(1)
  })

  test('a public view keeps its paginated lookup', async () => {
    const wrapper = await mountFilter({
      readOnly: true,
      isPublicView: true,
      view: { id: 9 },
    })
    expect(wrapper.find('button').exists()).toBe(false)
    expect(
      wrapper.get('paginated-dropdown-stub').attributes('aria-label')
    ).toBe('Destination has')
  })
})
