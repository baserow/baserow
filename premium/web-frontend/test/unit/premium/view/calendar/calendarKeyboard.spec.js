import moment from '@baserow/modules/core/moment'
import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import ViewDateSelector from '@baserow_premium/components/views/ViewDateSelector.vue'
import CalendarCard from '@baserow_premium/components/views/calendar/CalendarCard.vue'
import CalendarMonthDay from '@baserow_premium/components/views/calendar/CalendarMonthDay.vue'

describe('Calendar and timeline keyboard access', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new PremiumTestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    ['day', 'Day', '2024-07-09', '2024-07-11'],
    ['week', 'Week', '2024-06-30', '2024-07-14'],
    ['month', 'Month', '2024-06-01', '2024-08-01'],
    ['year', 'Year', '2023-01-01', '2025-01-01'],
  ])(
    'date selector arrows on the %s scale are named buttons moving one period',
    async (unit, name, previous, next) => {
      const wrapper = await testApp.mount(ViewDateSelector, {
        props: { selectedDate: moment.utc('2024-07-10'), unit },
      })
      const prev = wrapper.get(
        `button[aria-label="viewDateSelector.previous${name}"]`
      )
      const nextButton = wrapper.get(
        `button[aria-label="viewDateSelector.next${name}"]`
      )

      await prev.trigger('click')
      await nextButton.trigger('click')

      const [[first], [second]] = wrapper.emitted('date-selected')
      expect(first.format('YYYY-MM-DD')).toBe(previous)
      expect(second.format('YYYY-MM-DD')).toBe(next)
    }
  )

  test('a calendar card is focusable and opens its row on Enter', async () => {
    const row = { id: 1 }
    const wrapper = await testApp.mount(CalendarCard, {
      props: { row, fields: [], storePrefix: 'page/' },
    })

    expect(wrapper.attributes('tabindex')).toBe('0')
    await wrapper.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('edit-row')).toEqual([[row]])
  })

  test('the day "+" is a named button asking for a new row on that day', async () => {
    const day = { date: moment.utc('2024-12-18'), dateString: '2024-12-18' }
    const wrapper = await testApp.mount(CalendarMonthDay, {
      props: {
        day,
        fields: [],
        storePrefix: 'page/',
        readOnly: false,
        table: { id: 1 },
        database: { id: 1, workspace: { id: 1 } },
        view: { id: 1, decorations: [] },
      },
    })

    await wrapper
      .get('button[aria-label="calendarMonthDay.addRow"]')
      .trigger('click')

    expect(wrapper.emitted('create-row')).toEqual([[{ day }]])
  })
})
