import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import WidgetFilterConditions from '@baserow/modules/dashboard/components/widget/WidgetFilterConditions'

let testApp
beforeEach(() => {
  testApp = new TestApp()
  testApp.mock
    .onGet('/database/fields/table/7/')
    .reply(200, [{ id: 99, type: 'text', name: 'Name', primary: true }])
})
afterEach(() => testApp.afterEach())

const group = (filters = []) => ({
  filters,
  filter_groups: [],
  filter_type: 'AND',
})
const mountConditions = async ({
  addFirstFilter = true,
  filters,
  widgetType = 'text_filter',
  widget = { id: 2, type: widgetType, title: 'Filter' },
  emptyBehavior = 'apply_nothing',
} = {}) => {
  const wrapper = await testApp.mount(WidgetFilterConditions, {
    props: {
      widget,
      dashboard: { id: 1 },
      target: { id: 30, type: 'summary' },
      source: { id: 5, table_id: 7, filters: [] },
      link: {
        target_widget_id: 30,
        enabled: true,
        empty_behavior: emptyBehavior,
        group: group(filters),
      },
      addFirstFilter,
    },
  })
  await flushPromises()
  return wrapper
}

test('starts a link without conditions with one on the first field', async () => {
  const wrapper = await mountConditions()
  expect(wrapper.emitted('update')).toHaveLength(1)
  expect(wrapper.emitted('update')[0][0].group.filters).toEqual([
    expect.objectContaining({
      field: 99,
      type: 'equal',
      value: { formula: "get('widget_data.2')", mode: 'simple' },
    }),
  ])
})

test.each(['addFilter', 'addFilterGroup'])(
  'adds a compatible date condition with %s when the Date filter is empty',
  async (action) => {
    testApp.mock.onGet('/database/fields/table/7/').reply(200, [
      { id: 98, type: 'text', name: 'Customer', primary: false },
      { id: 99, type: 'date', name: 'Order date', primary: true },
    ])
    const wrapper = await mountConditions({
      widgetType: 'date_filter',
      emptyBehavior: 'apply_alternative',
    })
    const emptyCase = wrapper.findAll('.dashboard-widget-filters__case')[1]
    await emptyCase
      .findAll('button')
      .find(
        (button) =>
          button.text() === `localBaserowTableServiceConditionalForm.${action}`
      )
      .trigger('click')
    const { alternative_group: alternative } = wrapper
      .emitted('update')
      .at(-1)[0]
    expect(alternative.filters).toEqual([
      expect.objectContaining({
        field: 99,
        type: 'date_is',
        group: action === 'addFilter' ? null : alternative.filter_groups[0].id,
        value: { formula: '', mode: 'raw' },
      }),
    ])
  }
)

test.each([
  ['it was not asked to', { addFirstFilter: false }],
  [
    'the link already has conditions',
    {
      filters: [
        {
          id: 1,
          field: 99,
          type: 'contains',
          group: null,
          value: { formula: '', mode: 'raw' },
        },
      ],
    },
  ],
])('adds no condition when %s', async (_, options) => {
  const wrapper = await mountConditions(options)
  expect(wrapper.emitted('update')).toBeUndefined()
})

test.each([
  ['date', 'range', "get('widget_data.2')"],
  ['range', 'date', "get('widget_data.2.end')"],
])(
  'shows the cleared condition returned after switching from %s to %s',
  async (from, to, formula) => {
    testApp.mock
      .onGet('/database/fields/table/7/')
      .reply(200, [{ id: 99, type: 'date', name: 'Paid at', primary: true }])
    const widget = {
      id: 2,
      type: 'date_filter',
      mode: from,
      title: 'Payment date',
    }
    testApp.store.commit('dashboardApplication/SET_WIDGETS', [widget])
    const condition = {
      id: 1,
      field: 99,
      type: 'date_is_before',
      group: null,
      value: { formula, mode: 'simple' },
    }
    const wrapper = await mountConditions({ widget, filters: [condition] })
    expect(wrapper.get('.filters__value').text()).toContain('Payment date')
    await wrapper.setProps({
      widget: { ...widget, mode: to },
      link: {
        ...wrapper.props('link'),
        group: group([
          { ...condition, value: { formula: '', mode: 'simple' } },
        ]),
      },
    })
    await flushPromises()
    expect(wrapper.get('.filters__field').text()).toContain('Paid at')
    expect(wrapper.get('.filters__value').text()).not.toContain('Payment date')
    expect(wrapper.find('.filters__value [role="alert"]').exists()).toBe(false)
    expect(wrapper.emitted('update')).toBeUndefined()
  }
)
