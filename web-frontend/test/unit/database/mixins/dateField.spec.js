import { afterEach, describe, expect, test, vi } from 'vitest'
import moment from '@baserow/modules/core/moment'
import dateField from '@baserow/modules/database/mixins/dateField'

const dateTimeField = (timezone) => ({
  date_include_time: true,
  date_format: 'US',
  date_time_format: '12',
  date_force_timezone: timezone,
})

const emptyCell = (field) => {
  const cell = { field, momentDate: null, fieldDateFormat: 'MM/DD/YYYY' }
  for (const [name, method] of Object.entries(dateField.methods)) {
    cell[name] = method.bind(cell)
  }
  return cell
}

describe('dateField mixin', () => {
  afterEach(() => {
    vi.useRealTimers()
    process.env.TZ = 'UTC'
  })

  test('picking a date in an empty cell fills in the current time of the field timezone', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-10T22:50:24Z'))
    const field = dateTimeField('America/Los_Angeles')
    const cell = emptyCell(field)

    cell.chooseDate(field, new Date(2026, 11, 10))

    expect(moment(cell.copy).toISOString()).toBe('2026-12-10T22:50:24.000Z')
  })

  test('picking a date keeps a time that does not exist in the browser timezone', () => {
    process.env.TZ = 'America/Los_Angeles'
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2027-03-14T09:30:00Z'))
    const field = dateTimeField('America/Phoenix')
    const cell = emptyCell(field)

    cell.chooseDate(field, new Date(2027, 2, 14))

    expect(moment(cell.copy).toISOString()).toBe('2027-03-14T09:30:00.000Z')
  })
})
