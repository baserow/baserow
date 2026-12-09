import { mountSuspended } from '@nuxt/test-utils/runtime'

import DataSourceDropdown from '@baserow/modules/builder/components/dataSource/DataSourceDropdown'

const mountComponent = (props) =>
  mountSuspended(DataSourceDropdown, {
    props,
    global: {
      stubs: { DataSourceCreateEditModal: true },
    },
  })

describe('DataSourceDropdown', () => {
  test('shows each data source with the image of its service', async () => {
    const { $registry } = useNuxtApp()
    const wrapper = await mountComponent({
      modelValue: null,
      sharedDataSources: [],
      localDataSources: [
        { id: 1, name: 'Orders', type: 'postgresql_query', integration_id: 1 },
        {
          id: 2,
          name: 'Products',
          type: 'http_get',
          url: { formula: "'https://example.test'" },
        },
        { id: 3, name: 'Draft', type: null },
      ],
    })

    const images = wrapper
      .findAll('.select__item')
      .map((item) => item.find('.select__item-image'))
    expect(images[0].attributes('src')).toBe(
      $registry.get('integration', 'postgresql').image
    )
    expect(images[1].attributes('src')).toBe(
      $registry.get('service', 'http_get').image
    )
    expect(images[2].exists()).toBe(false)
  })

  const ORDERS = { id: 1, name: 'Orders', type: null }
  const CUSTOMERS = { id: 2, name: 'Customers', type: null }

  const sectionTitles = (wrapper) =>
    wrapper.findAll('.dropdown-section__title').map((title) => title.text())

  test("lists this page's data sources, then the shared ones", async () => {
    const wrapper = await mountComponent({
      modelValue: null,
      sharedDataSources: [CUSTOMERS],
      localDataSources: [ORDERS],
    })

    expect(sectionTitles(wrapper)).toEqual([
      'dataSourceDropdown.thisPage',
      'dataSourceDropdown.sharedDataSources',
    ])
    const sections = wrapper.findAll('.dropdown-section')
    expect(sections[0].text()).toContain('Orders')
    expect(sections[0].find('.data-source-dropdown__add').exists()).toBe(true)
    expect(sections[1].text()).toContain('Customers')
    // Adding is in this page's section rather than in the footer.
    expect(wrapper.find('.select__footer-button').exists()).toBe(false)
    expect(wrapper.find('.select__item-icon.iconoir-empty-page').exists()).toBe(
      false
    )
  })

  test('lists the data sources without sections when none are shared', async () => {
    const wrapper = await mountComponent({
      modelValue: null,
      sharedDataSources: [],
      localDataSources: [ORDERS],
    })

    expect(sectionTitles(wrapper)).toEqual([])
    expect(wrapper.text()).toContain('Orders')
    expect(wrapper.find('.select__footer-button').exists()).toBe(true)
  })

  test('lists the shared data sources without sections on the shared page', async () => {
    const wrapper = await mountComponent({
      modelValue: null,
      sharedDataSources: [CUSTOMERS],
    })

    expect(sectionTitles(wrapper)).toEqual([])
    expect(wrapper.text()).toContain('Customers')
    expect(wrapper.find('.select__footer-button').exists()).toBe(true)
  })

  test("hides this page's section during a search none of its data sources match", async () => {
    const wrapper = await mountComponent({
      modelValue: null,
      sharedDataSources: [CUSTOMERS],
      localDataSources: [ORDERS],
    })
    const addRow = () =>
      wrapper.find('.data-source-dropdown__add').element.closest('li')

    expect(addRow().classList).toContain('visible')

    wrapper.findComponent({ name: 'Dropdown' }).vm.search('cus')
    await wrapper.vm.$nextTick()

    // Only a matching data source keeps the section, and so adding, shown.
    expect(addRow().classList).not.toContain('visible')
  })
})
