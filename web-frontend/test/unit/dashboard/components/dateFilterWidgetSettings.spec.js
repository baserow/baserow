import { TestApp } from '@baserow/test/helpers/testApp'
import DateFilterWidgetSettings from '@baserow/modules/dashboard/components/widget/DateFilterWidgetSettings'

let testApp
beforeEach(() => {
  testApp = new TestApp()
})
afterEach(() => testApp.afterEach())

test('saves a default day separately from the viewer selection', async () => {
  const dispatch = vi.spyOn(testApp.store, 'dispatch').mockResolvedValue()
  const wrapper = await testApp.mount(DateFilterWidgetSettings, {
    props: {
      dashboard: { id: 1 },
      widget: { id: 2, type: 'date_filter', default_value: null },
    },
  })
  const input = wrapper.get('input[type="text"].form-input__input')
  await input.setValue('2026-12-04')
  await input.trigger('blur')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: 2,
    values: { default_value: '2026-12-04' },
    originalValues: { default_value: null },
  })
})

test('switching widgets discards the previous default date draft', async () => {
  const widget = { id: 2, type: 'date_filter', default_value: null }
  const wrapper = await testApp.mount(DateFilterWidgetSettings, {
    props: { dashboard: { id: 1 }, widget },
  })
  const input = () => wrapper.get('input[type="text"].form-input__input')
  await input().setValue('2026-02-31')
  await input().trigger('blur')
  expect(wrapper.find('.form-input--error').exists()).toBe(true)

  await wrapper.setProps({ widget: { ...widget, id: 3 } })
  expect(input().element.value).toBe('')
  expect(wrapper.find('.form-input--error').exists()).toBe(false)
})
