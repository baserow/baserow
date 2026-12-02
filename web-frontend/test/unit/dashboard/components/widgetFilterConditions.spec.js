import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import FilterWidgetSettings from '@baserow/modules/dashboard/components/widget/FilterWidgetSettings'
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
  emptyBehavior = 'apply_nothing',
} = {}) => {
  const wrapper = await testApp.mount(WidgetFilterConditions, {
    props: {
      widget: { id: 2, type: widgetType, title: 'Filter' },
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
  ['range', "get('widget_data.2')", true],
  ['date', 'concat(get("widget_data.2.end"), \'\')', true],
  ['range', "get('widget_data.2.start')", false],
  ['range', "get_property(get('widget_data.2'), 'start')", false],
  ['date', "get_property(get('widget_data.2'), 'end')", true],
  ['range', "if(true, get('widget_data.2'), '2026-12-01')", true],
  ['range', "if(false, get('widget_data.2'), '2026-12-01')", false],
  [
    'range',
    "if(is_empty(get('widget_data.2')), '2026-12-01', get('widget_data.2.end'))",
    false,
  ],
  [
    'range',
    "if(is_empty(get('widget_data.2')), '2026-12-01', get('widget_data.2'))",
    true,
  ],
  [
    'date',
    "get_property(if(true, get('widget_data.2'), get('widget_data.2')), 'end')",
    true,
  ],
  [
    'range',
    "get_property(if(true, get('widget_data.2'), get('widget_data.2')), 'end')",
    false,
  ],
  ['date', "'widget_data.2.end'", false],
])(
  'checks date condition operands in %s mode for %s',
  async (mode, formula, warn) => {
    testApp.mock
      .onGet('/database/fields/table/7/')
      .reply(200, [{ id: 99, type: 'date', name: 'Order date', primary: true }])
    const wrapper = await mountConditions({
      widgetType: 'date_filter',
      filters: [
        {
          id: 1,
          field: 99,
          type: 'date_is',
          group: null,
          value: { formula, mode: 'advanced' },
        },
      ],
    })
    await wrapper.setProps({ widget: { ...wrapper.props('widget'), mode } })
    const warning = wrapper.find('.filters__value [role="alert"]')
    expect(warning.exists()).toBe(warn)
    if (warn)
      expect(warning.text()).toBe(
        mode === 'range'
          ? 'dateRangeConditions.chooseBound'
          : 'dateRangeConditions.chooseDate'
      )
    expect(wrapper.emitted('update')).toBeUndefined()
  }
)

test('marks the link whose date operand needs editing after a mode change', async () => {
  const widget = {
    id: 2,
    type: 'date_filter',
    mode: 'date',
    target_filters: [
      {
        target_widget_id: 30,
        group: group([
          { value: { formula: "get('widget_data.2')", mode: 'simple' } },
        ]),
      },
      {
        target_widget_id: 31,
        group: group([{ value: { formula: '2026-12-01', mode: 'raw' } }]),
      },
    ],
  }
  testApp.store.commit('dashboardApplication/SET_WIDGETS', [
    widget,
    { id: 30, type: 'summary', title: 'Revenue', data_source_id: 4 },
    { id: 31, type: 'summary', title: 'Count', data_source_id: 4 },
  ])
  testApp.store.commit('dashboardApplication/SET_DATA_SOURCES', [
    { id: 4, table_id: 7, filters: [] },
  ])
  const wrapper = await testApp.mount(FilterWidgetSettings, {
    props: { widget, dashboard: { id: 1 } },
  })
  expect(wrapper.text()).not.toContain('dateRangeConditions.reviewConditions')
  await wrapper.setProps({ widget: { ...widget, mode: 'range' } })
  const cards = wrapper.findAll('.dashboard-widget-filter-target')
  expect(cards).toHaveLength(2)
  expect(cards[0].text()).toContain('dateRangeConditions.reviewConditions')
  expect(cards[1].text()).not.toContain('dateRangeConditions.reviewConditions')
})
