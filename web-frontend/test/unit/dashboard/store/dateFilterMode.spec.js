import { TestApp } from '@baserow/test/helpers/testApp'

let testApp
let store

beforeEach(() => {
  vi.useFakeTimers()
  testApp = new TestApp()
  store = testApp.store
  store.commit('dashboardApplication/SET_DASHBOARD_ID', 42)
})

afterEach(async () => {
  store.commit('dashboardApplication/RESET')
  vi.useRealTimers()
  await testApp.afterEach()
})

const change = (widgetId, value) =>
  store.dispatch('dashboardApplication/setWidgetValue', { widgetId, value })

test('changing the Date mode converts the viewer selection and keeps an explicit clear', async () => {
  const widgetId = 88
  const date = '2026-11-29'
  await store.dispatch('dashboardApplication/forceCreateWidget', {
    id: widgetId,
    type: 'date_filter',
    mode: 'date',
    default_value: '2026-12-02',
  })
  const setMode = (mode) =>
    store.dispatch('dashboardApplication/forceUpdateWidget', {
      widgetId,
      values: {
        mode,
        default_end_date: mode === 'range' ? '2026-12-02' : null,
      },
    })
  const current = () =>
    store.getters['dashboardApplication/getWidgetValues'][widgetId]
  await change(widgetId, date)
  await setMode('range')
  expect(current()).toEqual({ start: date, end: date })
  await setMode('date')
  expect(current()).toBe(date)
  await setMode('range')
  await change(widgetId, { start: date, end: '2026-12-01' })
  await setMode('date')
  expect(current()).toBe('')
  await setMode('range')
  expect(current()).toBe('')
})

test('a failed range-to-date settings save restores the full selected range', async () => {
  const widgetId = 88
  const selected = { start: '2026-11-29', end: '2026-12-01' }
  await store.dispatch('dashboardApplication/forceCreateWidget', {
    id: widgetId,
    type: 'date_filter',
    mode: 'range',
    default_value: null,
    default_end_date: null,
  })
  await change(widgetId, selected)
  vi.spyOn(store.$client, 'patch').mockRejectedValueOnce(
    new Error('Save failed')
  )
  const saving = store.dispatch('dashboardApplication/updateWidget', {
    widgetId,
    values: { mode: 'date' },
    originalValues: { mode: 'range' },
  })
  const failure = saving.catch((error) => error)
  expect(store.getters['dashboardApplication/getWidgetValues'][widgetId]).toBe(
    ''
  )
  await vi.advanceTimersByTimeAsync(1000)
  expect(await failure).toEqual(new Error('Save failed'))
  expect(
    store.getters['dashboardApplication/getWidgetValues'][widgetId]
  ).toEqual(selected)
})
