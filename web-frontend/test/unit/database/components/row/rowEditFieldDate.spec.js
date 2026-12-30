import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'
import moment from '@baserow/modules/core/moment'
import RowEditFieldDate from '@baserow/modules/database/components/row/RowEditFieldDate'

describe('RowEditFieldDate', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.useRealTimers()
    process.env.TZ = 'UTC'
    await testApp.afterEach()
  })

  test('saves a date entered without key presses', async () => {
    const wrapper = await testApp.mount(RowEditFieldDate, {
      props: {
        field: {
          id: 1,
          name: 'Date',
          type: 'date',
          date_format: 'ISO',
          date_include_time: false,
          date_force_timezone: null,
        },
        value: null,
        readOnly: false,
        required: true,
        touched: true,
        workspaceId: 0,
      },
      global: { stubs: { DatePicker: true } },
    })
    const input = wrapper.find('input')

    expect(input.attributes('aria-describedby')).toBe(
      wrapper.get('.control__messages--error').attributes('id')
    )
    await input.trigger('focus')
    await input.setValue('2026-11-05')
    expect(input.attributes('aria-invalid')).toBeUndefined()
    await input.trigger('blur')

    expect(wrapper.emitted('update')).toEqual([['2026-11-05', null]])
    await wrapper.setProps({ value: '2026-11-05' })
    expect(wrapper.text()).not.toContain('error.requiredField')
    expect(input.attributes('aria-describedby')).toBeUndefined()
  })

  const pickDateInEmptyCell = async (timezone, pickedDay) => {
    const wrapper = await testApp.mount(RowEditFieldDate, {
      props: {
        field: {
          id: 1,
          name: 'Date',
          type: 'date',
          date_format: 'US',
          date_include_time: true,
          date_time_format: '12',
          date_force_timezone: timezone,
        },
        value: null,
        readOnly: false,
        required: false,
        touched: false,
        workspaceId: 0,
      },
      global: {
        stubs: {
          DatePicker: {
            template: '<button class="pick" @click="pick" />',
            emits: ['update:modelValue'],
            methods: {
              pick() {
                this.$emit('update:modelValue', pickedDay)
              },
            },
          },
        },
      },
    })
    const input = wrapper.find('input')

    await input.trigger('focus')
    await wrapper.find('button.pick').trigger('click')
    await input.trigger('blur')

    const [[saved]] = wrapper.emitted('update')
    return moment(saved).toISOString()
  }

  test('picking a date in an empty cell saves the current time of the field timezone', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-10T22:50:24Z'))

    const saved = await pickDateInEmptyCell(
      'America/Los_Angeles',
      new Date(2026, 11, 10)
    )

    expect(saved).toBe('2026-12-10T22:50:24.000Z')
  })

  test('picking a date keeps a time that does not exist in the browser timezone', async () => {
    process.env.TZ = 'America/Los_Angeles'
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2027-03-14T09:30:00Z'))

    const saved = await pickDateInEmptyCell(
      'America/Phoenix',
      new Date(2027, 2, 14)
    )

    expect(saved).toBe('2027-03-14T09:30:00.000Z')
  })
})
