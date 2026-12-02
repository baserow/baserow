import { TestApp } from '@baserow/test/helpers/testApp'
import AutomaticSnapshotScheduleForm from '@baserow_enterprise/components/automaticSnapshots/AutomaticSnapshotScheduleForm'

const schedule = (values = {}) => ({
  interval: 'DAY',
  timezone: 'UTC',
  minute: 27,
  hour: 17,
  day_of_week: 0,
  day_of_month: 1,
  ...values,
})

describe('AutomaticSnapshotScheduleForm', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountComponent = (defaultValues, minIntervalMinutes) =>
    testApp.mount(AutomaticSnapshotScheduleForm, {
      props: { defaultValues, minIntervalMinutes },
    })

  test('selects an allowed interval for a schedule that repeats too often', async () => {
    const wrapper = await mountComponent(schedule({ interval: 'HOUR' }), 1440)

    expect(wrapper.vm.getFormValues()).toMatchObject({
      interval: 'DAY',
      hour: 17,
      minute: 27,
    })
    expect(wrapper.vm.values.time).toBe('17:27')
    expect(wrapper.find('input[type="time"]').exists()).toBe(true)
    expect(wrapper.text()).toContain(
      'automaticSnapshots.intervalNoLongerAllowed'
    )
  })

  test('keeps an allowed interval', async () => {
    const wrapper = await mountComponent(schedule({ interval: 'HOUR' }), 60)

    expect(wrapper.vm.getFormValues().interval).toBe('HOUR')
    expect(wrapper.text()).not.toContain(
      'automaticSnapshots.intervalNoLongerAllowed'
    )
  })
})
