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
  vi.restoreAllMocks()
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

test('saves a pending default before switching mode and uses the dates returned by the server', async () => {
  const id = 88
  const widget = {
    id,
    type: 'date_filter',
    mode: 'date',
    default_value: '2026-03-01',
    default_end_date: null,
  }
  await store.dispatch('dashboardApplication/forceCreateWidget', widget)
  const saved = { ...widget, default_value: '2026-03-04' }
  // Another editor changes the default after the first save reaches the server.
  const converted = {
    ...widget,
    mode: 'range',
    default_value: '2026-03-06',
    default_end_date: '2026-03-06',
  }
  const patch = vi
    .spyOn(store.$client, 'patch')
    .mockResolvedValueOnce({ data: saved })
    .mockResolvedValueOnce({ data: converted })
  const save = store.dispatch('dashboardApplication/updateWidget', {
    widgetId: id,
    values: { default_value: saved.default_value },
    originalValues: { default_value: widget.default_value },
  })
  const switchMode = store.dispatch('dashboardApplication/updateWidget', {
    widgetId: id,
    values: { mode: 'range' },
    originalValues: { mode: 'date' },
    optimistic: false,
  })
  expect(store.state.dashboardApplication.widgets[0].mode).toBe('date')
  await vi.advanceTimersByTimeAsync(1000)
  await Promise.all([save, switchMode])
  expect(patch.mock.calls.map(([, values]) => values)).toEqual([
    { default_value: '2026-03-04' },
    { mode: 'range' },
  ])
  expect(store.state.dashboardApplication.widgetValues[id]).toEqual({
    start: '2026-03-06',
    end: '2026-03-06',
  })
})

test('holds later settings edits until the server confirms the new mode', async () => {
  const widget = {
    id: 88,
    type: 'date_filter',
    mode: 'range',
    default_value: '2026-03-01',
    default_end_date: '2026-03-05',
    title: 'Order date',
  }
  await store.dispatch('dashboardApplication/forceCreateWidget', widget)
  const confirmed = {
    ...widget,
    mode: 'date',
    default_value: null,
    default_end_date: null,
  }
  let confirmMode
  const patch = vi
    .spyOn(store.$client, 'patch')
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          confirmMode = () => resolve({ data: confirmed })
        })
    )
    .mockResolvedValueOnce({ data: { ...confirmed, title: 'Paid on' } })

  const switching = store.dispatch('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { mode: 'date' },
    originalValues: { mode: 'range' },
    optimistic: false,
  })
  const renaming = store.dispatch('dashboardApplication/updateWidget', {
    widgetId: widget.id,
    values: { title: 'Paid on' },
    originalValues: { title: widget.title },
  })
  await vi.advanceTimersByTimeAsync(1000)
  expect(patch).toHaveBeenCalledExactlyOnceWith('/dashboard/widgets/88/', {
    mode: 'date',
  })
  expect(store.state.dashboardApplication.widgetValues[widget.id]).toEqual({
    start: widget.default_value,
    end: widget.default_end_date,
  })

  confirmMode()
  await switching
  await vi.advanceTimersByTimeAsync(1000)
  await renaming
  expect(patch).toHaveBeenLastCalledWith('/dashboard/widgets/88/', {
    title: 'Paid on',
  })
  expect(store.state.dashboardApplication.widgetValues[widget.id]).toBe('')
})
