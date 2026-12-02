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
