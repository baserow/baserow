import { DOMWrapper } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import DateFilterWidgetSettings from '@baserow/modules/dashboard/components/widget/DateFilterWidgetSettings'

let testApp
beforeEach(() => {
  testApp = new TestApp()
})
afterEach(() => testApp.afterEach())

test('omits optional labels from appearance settings and allows clearing the default day', async () => {
  const widget = { id: 2, type: 'date_filter', default_value: '2026-03-04' }
  const dispatch = vi.spyOn(testApp.store, 'dispatch').mockResolvedValue()
  const wrapper = await testApp.mount(DateFilterWidgetSettings, {
    props: { dashboard: { id: 1 }, widget },
  })
  const appearance = wrapper
    .findAll('section')
    .find(
      (section) => section.find('h3').text() === 'textFilterWidget.howItLooks'
    )
  expect(appearance.text()).not.toContain('common.optional')
  await appearance
    .get('button[aria-label="textFilterWidget.clear"]')
    .trigger('click')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { default_value: null },
    originalValues: { default_value: '2026-03-04' },
  })
})

test('changes the display format and edits the default day in that format', async () => {
  const widget = {
    id: 2,
    type: 'date_filter',
    default_value: '2026-03-04',
    date_format: 'ISO',
  }
  const dispatch = vi.spyOn(testApp.store, 'dispatch').mockResolvedValue()
  const wrapper = await testApp.mount(DateFilterWidgetSettings, {
    props: { dashboard: { id: 1 }, widget },
  })

  const dropdown = wrapper.getComponent({ name: 'DateFormatDropdown' })
  await dropdown.get('.dropdown__selected').trigger('click')
  const european = dropdown
    .findAll('.select__item-link')
    .find((option) => option.text().includes('dateFormatEuropean'))
  await european.trigger('click')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { date_format: 'EU' },
    originalValues: { date_format: 'ISO' },
  })

  await wrapper.setProps({ widget: { ...widget, date_format: 'EU' } })
  const input = wrapper.get('input.form-input__input')
  expect(input.element.value).toBe('04/03/2026')
  await input.setValue('06/07/2026')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { default_value: '2026-07-06' },
    originalValues: { default_value: '2026-03-04' },
  })
})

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

test('converts a default day when selecting range mode and saves complete default ranges', async () => {
  const widget = {
    id: 2,
    type: 'date_filter',
    mode: 'date',
    date_format: 'ISO',
    default_value: '2026-03-04',
    default_end_date: null,
  }
  const dispatch = vi.spyOn(testApp.store, 'dispatch').mockResolvedValue()
  const wrapper = await testApp.mount(DateFilterWidgetSettings, {
    props: { dashboard: { id: 1 }, widget },
    global: { stubs: { teleport: false } },
  })
  await wrapper.get('button[title="dateFilterWidget.range"]').trigger('click')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { mode: 'range', default_end_date: '2026-03-04' },
    originalValues: { mode: 'date', default_end_date: null },
  })
  const range = { ...widget, mode: 'range', default_end_date: '2026-03-04' }
  await wrapper.setProps({ widget: range })
  await wrapper.get('button[aria-haspopup="dialog"]').trigger('click')
  const [start, end] = new DOMWrapper(document.body)
    .get('[role=dialog].dashboard-date-range__context')
    .findAll('input.form-input__input')
  expect(start.element.value).toBe('2026-03-04')
  expect(end.element.value).toBe('2026-03-04')
  dispatch.mockClear()
  await start.setValue('2026-03-05')
  expect(dispatch).not.toHaveBeenCalled()
  await end.setValue('2026-03-08')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { default_value: '2026-03-05', default_end_date: '2026-03-08' },
    originalValues: {
      default_value: '2026-03-04',
      default_end_date: '2026-03-04',
    },
  })
  await wrapper.setProps({
    widget: {
      ...range,
      default_value: '2026-03-05',
      default_end_date: '2026-03-08',
    },
  })
  await wrapper.get('button[title="dateFilterWidget.date"]').trigger('click')
  expect(dispatch).toHaveBeenCalledWith('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { mode: 'date', default_value: null, default_end_date: null },
    originalValues: {
      mode: 'range',
      default_value: '2026-03-05',
      default_end_date: '2026-03-08',
    },
  })
})
