import flushPromises from 'flush-promises'

import moment from '@baserow/modules/core/moment'
import PaginatedDropdown from '@baserow/modules/core/components/PaginatedDropdown'
import TimezoneDropdown from '@baserow/modules/core/components/TimezoneDropdown'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('TimezoneDropdown component', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountComponent = (props = {}) =>
    testApp.mount(TimezoneDropdown, {
      props: { modelValue: 'Europe/Paris', ...props },
    })

  test('passes the current zone to the dropdown as value and display name', async () => {
    const wrapper = await mountComponent()

    const dropdown = wrapper.getComponent(PaginatedDropdown)
    expect(dropdown.props('value')).toBe('Europe/Paris')
    expect(dropdown.props('initialDisplayName')).toBe('Europe/Paris')
    expect(wrapper.get('.dropdown__selected').text()).toContain('Europe/Paris')
  })

  test('fetches the zones matching the search', async () => {
    const wrapper = await mountComponent()
    const fetchPage = wrapper.getComponent(PaginatedDropdown).props('fetchPage')

    expect(fetchPage(1, 'amster')).toEqual({
      data: {
        count: 1,
        next: null,
        previous: null,
        results: [{ id: 'Europe/Amsterdam', value: 'Europe/Amsterdam' }],
      },
    })
  })

  test('fetches 100 zones per page while more remain', async () => {
    const wrapper = await mountComponent()
    const fetchPage = wrapper.getComponent(PaginatedDropdown).props('fetchPage')
    const names = moment.tz.names()
    const lastPage = Math.ceil(names.length / 100)

    const first = fetchPage(1, '')
    expect(first.data.count).toBe(names.length)
    expect(first.data.next).toBe(2)
    expect(first.data.previous).toBeNull()
    expect(first.data.results.map(({ value }) => value)).toEqual(
      names.slice(0, 100)
    )

    const second = fetchPage(2, null)
    expect(second.data.next).toBe(3)
    expect(second.data.previous).toBe(1)
    expect(second.data.results.map(({ value }) => value)).toEqual(
      names.slice(100, 200)
    )

    const last = fetchPage(lastPage, '')
    expect(last.data.next).toBeNull()
    expect(last.data.previous).toBe(lastPage - 1)
    expect(last.data.results.map(({ value }) => value)).toEqual(
      names.slice((lastPage - 1) * 100)
    )
  })

  test('emits the zone that is chosen', async () => {
    const wrapper = await mountComponent()

    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    await wrapper.get('.select__search-input').setValue('amster')
    await vi.waitFor(() =>
      expect(wrapper.get('.select__items').text()).not.toContain('Africa')
    )
    await wrapper
      .findAll('.select__item-link')
      .find((item) => item.text().includes('Europe/Amsterdam'))
      .trigger('click')

    expect(wrapper.emitted('update:modelValue')).toEqual([['Europe/Amsterdam']])
  })
})
