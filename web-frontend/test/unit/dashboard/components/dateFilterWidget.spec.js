import { DOMWrapper } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import DashboardWidget from '@baserow/modules/dashboard/components/widget/DashboardWidget'

const widget = {
  id: 25,
  type: 'date_filter',
  title: 'Order date',
  default_value: '2024-02-29',
}

let testApp
beforeEach(() => {
  testApp = new TestApp()
})
afterEach(async () => {
  await testApp.afterEach()
})

test.each([
  ['EU', '29/02/2024', '04/03/2024'],
  ['US', '02/29/2024', '03/04/2024'],
])('displays and reads dates in %s format', async (format, initial, entry) => {
  const formattedWidget = { ...widget, date_format: format }
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [
    formattedWidget,
  ])
  const type = store.$registry.get('dashboardWidget', widget.type)
  const wrapper = await testApp.mount(type.component, {
    props: { widget: formattedWidget },
  })
  const input = wrapper.get('input')
  expect(input.element.value).toBe(initial)
  await input.setValue(entry)
  expect(store.getters['dashboardApplication/getWidgetValues'][widget.id]).toBe(
    '2024-03-04'
  )

  await wrapper.setProps({ widget: { ...formattedWidget, date_format: 'ISO' } })
  expect(input.element.value).toBe('2024-03-04')
})

test('shows the date format in the filter indicator on the target widget', async () => {
  const target = { id: 8, type: 'summary', data_source_id: 7, title: 'Count' }
  const store = testApp.store
  store.commit('dashboardApplication/SET_WIDGETS', [
    { ...widget, date_format: 'EU', target_widget_ids: [target.id] },
    target,
  ])
  store.commit('dashboardApplication/SET_WIDGET_VALUE', {
    widgetId: widget.id,
    value: '2026-03-04',
  })
  store.commit('dashboardApplication/UPDATE_DATA', {
    dataSourceId: target.data_source_id,
    values: { result: 2, _is_filtered: true },
  })
  const wrapper = await testApp.mount(DashboardWidget, {
    props: { dashboard: { workspace: { id: 1 } }, widget: target },
  })
  expect(wrapper.get('.dashboard-widget__filter-values').text()).toBe(
    '04/03/2026'
  )
})

test('applies a complete date and keeps the last selection while typing', async () => {
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [widget])
  const type = store.$registry.get('dashboardWidget', widget.type)
  const wrapper = await testApp.mount(type.component, { props: { widget } })
  const selected = () =>
    store.getters['dashboardApplication/getWidgetValues'][widget.id]
  const input = wrapper.get('input')
  expect(input.element.value).toBe('2024-02-29')
  await input.setValue('')
  expect(selected()).toBe('2024-02-29')
  await input.setValue('2025-02-')
  expect(selected()).toBe('2024-02-29')
  await input.setValue('2025-02-29')
  expect(selected()).toBe('2024-02-29')
  await input.setValue('2025-02-28')
  expect(selected()).toBe('2025-02-28')
  await wrapper
    .get('button[aria-label="textFilterWidget.clear"]')
    .trigger('click')
  expect(input.element.value).toBe('')
  expect(selected()).toBe('')
})

test('clearing overrides default changes until the dashboard is reopened', async () => {
  const store = testApp.store
  const selected = () =>
    store.getters['dashboardApplication/getWidgetValues'][widget.id]
  await store.dispatch('dashboardApplication/forceSetWidgets', [widget])
  expect(selected()).toBe('2024-02-29')
  await store.dispatch('dashboardApplication/setWidgetValue', {
    widgetId: widget.id,
    value: '',
  })
  const updated = { ...widget, default_value: '2026-12-01' }
  await store.dispatch('dashboardApplication/forceSetWidgets', [updated])
  expect(selected()).toBe('')
  await store.dispatch('dashboardApplication/reset')
  await store.dispatch('dashboardApplication/forceSetWidgets', [updated])
  expect(selected()).toBe('2026-12-01')
})

test.each(['keydown.enter', 'blur'])(
  'commits a manually emptied date on %s',
  async (event) => {
    const store = testApp.store
    await store.dispatch('dashboardApplication/forceSetWidgets', [widget])
    const type = store.$registry.get('dashboardWidget', widget.type)
    const wrapper = await testApp.mount(type.component, { props: { widget } })
    const input = wrapper.get('input')
    await input.setValue('')
    expect(
      store.getters['dashboardApplication/getWidgetValues'][widget.id]
    ).toBe('2024-02-29')
    await input.trigger(event)
    expect(
      store.getters['dashboardApplication/getWidgetValues'][widget.id]
    ).toBe('')
  }
)

test('applies both range endpoints together and retains the last valid range while editing', async () => {
  const rangeWidget = {
    ...widget,
    mode: 'range',
    date_format: 'EU',
    default_value: null,
    default_end_date: null,
  }
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [rangeWidget])
  const type = store.$registry.get('dashboardWidget', widget.type)
  const wrapper = await testApp.mount(type.component, {
    props: { widget: rangeWidget },
    global: { stubs: { teleport: false } },
  })
  const selection = () =>
    store.getters['dashboardApplication/getWidgetValues'][widget.id]
  await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
  const trigger = wrapper.get('button[aria-haspopup="dialog"]')
  expect(trigger.attributes('aria-labelledby')).toBe(
    wrapper.get('label span').attributes('id')
  )
  const dialog = new DOMWrapper(document.body).get(
    '[role=dialog].dashboard-date-range__context'
  )
  const [start, end] = dialog.findAll('input.form-input__input')
  expect(dialog.findAll('.form-input__suffix')).toHaveLength(0)
  await start.setValue('29/02/2024')
  expect(
    dialog.find('button[aria-label="dateFilterWidget.clearStartDate"]').exists()
  ).toBe(true)
  expect(selection()).toBe('')
  await end.setValue('28/02/2024')
  expect(start.attributes('aria-invalid')).toBeUndefined()
  expect(end.attributes('aria-invalid')).toBe('true')
  expect(end.attributes('aria-describedby')).toBe(
    dialog.get('.control__messages--error').attributes('id')
  )
  expect(selection()).toBe('')
  await end.setValue('29/02/2024')
  expect(selection()).toEqual({ start: '2024-02-29', end: '2024-02-29' })
  await start.setValue('31/02/2024')
  await end.setValue('02/03/2024')
  expect(selection()).toEqual({ start: '2024-02-29', end: '2024-02-29' })
  await start.setValue('01/03/2024')
  expect(selection()).toEqual({ start: '2024-03-01', end: '2024-03-02' })
  await end.setValue('')
  await end.trigger('blur')
  expect(selection()).toEqual({ start: '2024-03-01', end: '2024-03-02' })
  const clears = wrapper.findAll('button[aria-label="textFilterWidget.clear"]')
  expect(clears).toHaveLength(1)
  await clears[0].trigger('click')
  expect(selection()).toBe('')
})

test('preserves an unfinished start when the default end changes remotely', async () => {
  const range = {
    ...widget,
    mode: 'range',
    default_value: '2026-03-01',
    default_end_date: '2026-03-10',
  }
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [range])
  const type = store.$registry.get('dashboardWidget', range.type)
  const wrapper = await testApp.mount(type.component, {
    props: { widget: range },
    global: { stubs: { teleport: false } },
  })
  await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
  const [start, end] = new DOMWrapper(document.body)
    .get('[role=dialog]')
    .findAll('input.form-input__input')
  const selection = () =>
    store.getters['dashboardApplication/getWidgetValues'][range.id]

  await start.setValue('')
  await store.dispatch('dashboardApplication/handleWidgetUpdated', {
    ...range,
    default_end_date: '2026-03-15',
  })
  expect(start.element.value).toBe('')
  expect(end.element.value).toBe('2026-03-15')

  await end.setValue('2026-03-20')
  expect(selection()).toEqual({ start: '2026-03-01', end: '2026-03-15' })
  await start.setValue('2026-03-05')
  expect(selection()).toEqual({ start: '2026-03-05', end: '2026-03-20' })
})

test.each([
  ['clearStartDate', 0, '2026-12-25', '2026-12-24'],
  ['clearEndDate', 1, '2026-12-23', '2026-12-26'],
])(
  'clears only that range field with %s',
  async (label, index, otherDate, replacement) => {
    const range = {
      ...widget,
      mode: 'range',
      default_value: '2026-12-23',
      default_end_date: '2026-12-25',
    }
    const store = testApp.store
    await store.dispatch('dashboardApplication/forceSetWidgets', [range])
    const type = store.$registry.get('dashboardWidget', range.type)
    const wrapper = await testApp.mount(type.component, {
      props: { widget: range },
      global: { stubs: { teleport: false } },
    })
    await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
    const dialog = new DOMWrapper(document.body).get('[role=dialog]')
    const fields = dialog.findAll('.form-input')
    const field = fields[index]
    const input = field.get('input')
    const otherInput = fields[1 - index].get('input')
    const clearButton = `button[aria-label="dateFilterWidget.${label}"]`
    await field.get(clearButton).trigger('click')

    expect(input.element.value).toBe('')
    expect(otherInput.element.value).toBe(otherDate)
    expect(field.find(clearButton).exists()).toBe(false)
    expect(field.find('.form-input__suffix').exists()).toBe(false)
    expect(
      store.getters['dashboardApplication/getWidgetValues'][range.id]
    ).toEqual({
      start: '2026-12-23',
      end: '2026-12-25',
    })

    await input.setValue(replacement)
    expect(field.find(clearButton).exists()).toBe(true)
    expect(
      store.getters['dashboardApplication/getWidgetValues'][range.id]
    ).toEqual({
      start: index === 0 ? replacement : otherDate,
      end: index === 1 ? replacement : otherDate,
    })
  }
)

test('selects both calendar endpoints and displays the edited range in the configured format', async () => {
  const range = {
    ...widget,
    mode: 'range',
    date_format: 'US',
    default_value: '2024-02-10',
    default_end_date: '2024-02-20',
  }
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [range])
  const type = store.$registry.get('dashboardWidget', range.type)
  const wrapper = await testApp.mount(type.component, {
    props: { widget: range },
    global: {
      stubs: {
        teleport: false,
        DatePicker: {
          template:
            '<button v-for="day in [12, 29]" @click="chooseDay(day)">{{ day }}</button>',
          emits: ['update:modelValue'],
          methods: {
            chooseDay(day) {
              this.$emit('update:modelValue', new Date(2024, 1, day))
            },
          },
        },
      },
    },
  })
  const body = new DOMWrapper(document.body)
  const button = wrapper.get('button[aria-haspopup="dialog"]')
  expect(button.text()).toBe('02/10/2024 – 02/20/2024')
  await button.trigger('click')
  const dialog = body.get('[role=dialog].dashboard-date-range__context')
  expect(dialog.element.contains(document.activeElement)).toBe(true)
  const [start, end] = dialog.findAll('input.form-input__input')
  const chooseDay = async (input, day) => {
    await input.trigger('focus')
    const calendar = body.get('.datepicker-context:not(.visibility-hidden)')
    await calendar
      .findAll('button')
      .find((cell) => cell.text() === day)
      .trigger('click')
  }
  await chooseDay(start, '12')
  await chooseDay(end, '29')
  expect(
    store.getters['dashboardApplication/getWidgetValues'][range.id]
  ).toEqual({
    start: '2024-02-12',
    end: '2024-02-29',
  })
  expect(button.text()).toBe('02/12/2024 – 02/29/2024')
  await end.trigger('keydown.esc')
  expect(button.attributes('aria-expanded')).toBe('false')
  expect(document.activeElement).toBe(button.element)
})
