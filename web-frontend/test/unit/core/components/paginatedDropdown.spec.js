import { defineComponent, h } from 'vue'
import { DOMWrapper } from '@vue/test-utils'

import PaginatedDropdown from '@baserow/modules/core/components/PaginatedDropdown'
import FormGroup from '@baserow/modules/core/components/FormGroup'
import { TestApp } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'

describe('PaginatedDropdown component', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const results = [
    { id: 1, value: 'Alpha' },
    { id: 2, value: '' },
  ]
  const fetchPage = () =>
    Promise.resolve({ data: { results, count: results.length } })

  test('carries the group metadata to the focused search without duplicating the trigger ID', async () => {
    const wrapper = await testApp.mount(FormGroup, {
      props: {
        label: 'Timezone',
        required: true,
        helperText: 'Local time',
        errorMessage: 'Choose a zone',
      },
      slots: {
        default: () => h(PaginatedDropdown, { id: 'timezone', fetchPage }),
      },
    })
    const trigger = wrapper.get('.dropdown')
    expect(trigger.attributes('id')).toBe('timezone')
    trigger.element.focus()
    await flushPromises()
    const input = wrapper.get('input')
    expect(document.activeElement).toBe(input.element)
    expect(wrapper.findAll('#timezone')).toHaveLength(1)
    expect(trigger.attributes('aria-describedby')).toBeUndefined()
    expect(wrapper.get('#' + input.attributes('aria-labelledby')).text()).toBe(
      'Timezone'
    )
    const descriptions = () =>
      input
        .attributes('aria-describedby')
        .split(' ')
        .map((id) => wrapper.get('#' + id).text())
    expect(descriptions()).toEqual(['Local time', 'Choose a zone'])
    expect(input.attributes('aria-invalid')).toBe('true')
    await wrapper.setProps({ errorMessage: '' })
    expect(input.attributes('aria-invalid')).toBeUndefined()
    expect(descriptions()).toEqual(['Local time'])
  })

  const labelFn = (row) => (row.value === '' ? `Unnamed ${row.id}` : row.value)

  const mountComponent = (props = {}) =>
    testApp.mount(PaginatedDropdown, { props: { fetchPage, ...props } })

  test('valueName as a function renders the computed name per item', async () => {
    const wrapper = await mountComponent({ valueName: labelFn })
    await wrapper.vm.fetch(1, null)
    await flushPromises()
    expect(wrapper.text()).toContain('Alpha')
    expect(wrapper.text()).toContain('Unnamed 2')
  })

  test('valueName as a string still reads the property', async () => {
    const wrapper = await mountComponent({ valueName: 'value' })
    await wrapper.vm.fetch(1, null)
    await flushPromises()
    expect(wrapper.text()).toContain('Alpha')
  })

  test('exposes each result to a custom item component', async () => {
    const CustomResult = defineComponent({
      props: {
        result: { type: Object, required: true },
        name: { type: String, required: true },
        value: { type: Number, required: true },
      },
      template:
        '<li class="custom-result">{{ value }}:{{ name }}:{{ result.value }}</li>',
    })
    const wrapper = await testApp.mount(PaginatedDropdown, {
      props: {
        fetchPage,
        valueName: labelFn,
        resultItemComponent: CustomResult,
      },
    })
    await wrapper.vm.fetch(1, null)
    await flushPromises()

    expect(wrapper.findAll('.custom-result')).toHaveLength(2)
    expect(wrapper.findAll('.custom-result')[1].text()).toBe('2:Unnamed 2:')
  })

  test('uses idName to de-duplicate appended pages', async () => {
    const pagedFetch = (page) =>
      Promise.resolve({
        data: {
          results: [{ key: page, value: `Page ${page}` }],
          count: 2,
        },
      })
    const wrapper = await testApp.mount(PaginatedDropdown, {
      props: {
        fetchPage: pagedFetch,
        idName: 'key',
        valueName: 'value',
      },
    })

    await wrapper.vm.fetch(1, null)
    await wrapper.vm.fetch(2, null, false)
    await flushPromises()

    expect(wrapper.vm.results).toEqual([
      { key: 1, value: 'Page 1' },
      { key: 2, value: 'Page 2' },
    ])
  })

  test('select includes the resolved item when includeDisplayNameInSelectedEvent', async () => {
    const wrapper = await mountComponent({
      valueName: labelFn,
      includeDisplayNameInSelectedEvent: true,
    })
    await wrapper.vm.fetch(1, null)
    await flushPromises()

    wrapper.vm.select(2)

    const emitted = wrapper.emitted('input')
    expect(emitted[emitted.length - 1][0]).toEqual({
      value: 2,
      displayName: 'Unnamed 2',
      item: { id: 2, value: '' },
    })
  })

  test('keyboard selection uses server results without filtering their labels locally', async () => {
    const remoteFetch = vi.fn(fetchPage)
    const wrapper = await mountComponent({
      fetchPage: remoteFetch,
      fetchOnOpen: true,
      debounceTime: 0,
      addEmptyItem: false,
    })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    await wrapper
      .get('.select__search-input')
      .setValue('a matching server alias')
    await vi.waitFor(() =>
      expect(remoteFetch).toHaveBeenLastCalledWith(1, 'a matching server alias')
    )
    await flushPromises()

    expect(wrapper.get('.select__item').classes()).not.toContain('hidden')
    const body = new DOMWrapper(document.body)
    await body.trigger('keydown', { key: 'ArrowDown' })
    await body.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('update:modelValue')).toEqual([[1]])
  })
  test('does not fetch while disabled, including a disabled click', async () => {
    const fetch = vi.fn(fetchPage)
    const wrapper = await mountComponent({ fetchPage: fetch, disabled: true })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
    await wrapper.setProps({ disabled: false })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  test('ignores an old replacement after refreshing the open list', async () => {
    let resolveOld
    const fetch = vi
      .fn()
      .mockReturnValueOnce(
        new Promise((resolve) => {
          resolveOld = resolve
        })
      )
      .mockResolvedValue({
        data: { results: [{ id: 2, value: 'Current choice' }], count: 1 },
      })
    const wrapper = await mountComponent({
      fetchPage: fetch,
      fetchOnOpen: true,
    })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    await wrapper.setProps({ refreshKey: 1 })
    await flushPromises()
    resolveOld({
      data: { results: [{ id: 1, value: 'Stale choice' }], count: 1 },
    })
    await flushPromises()
    expect(wrapper.get('.select__items').text()).toContain('Current choice')
    expect(wrapper.get('.select__items').text()).not.toContain('Stale choice')
  })

  test('ignores an old appended page after invalidation', async () => {
    let resolveOldPage
    const fetch = vi
      .fn()
      .mockResolvedValueOnce({
        data: { results: [{ id: 1, value: 'First choice' }], count: 3 },
      })
      .mockReturnValueOnce(
        new Promise((resolve) => {
          resolveOldPage = resolve
        })
      )
      .mockResolvedValue({
        data: { results: [{ id: 3, value: 'Current choice' }], count: 1 },
      })
    const wrapper = await mountComponent({
      fetchPage: fetch,
      fetchOnOpen: true,
    })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    const items = wrapper.get('.select__items')
    Object.defineProperties(items.element, {
      scrollHeight: { value: 100, configurable: true },
      clientHeight: { value: 10, configurable: true },
      scrollTop: { value: 90, configurable: true },
    })
    await items.trigger('scroll')
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(2)
    await wrapper.setProps({ refreshKey: 1 })
    await flushPromises()
    resolveOldPage({
      data: { results: [{ id: 2, value: 'Stale page' }], count: 3 },
    })
    await flushPromises()
    expect(items.text()).toContain('Current choice')
    expect(items.text()).not.toContain('Stale page')
    expect(items.text()).not.toContain('First choice')
  })

  test('Escape returns focus to the external trigger and hides the list once', async () => {
    const trigger = await testApp.mount({
      template: '<button>Choose</button>',
    })
    const wrapper = await mountComponent({ showInput: false })
    await wrapper.vm.show(trigger.element)
    await flushPromises()
    const search = wrapper.get('.select__search-input')
    expect(document.activeElement).toBe(search.element)

    await search.trigger('keydown', { key: 'Escape' })
    expect(document.activeElement).toBe(trigger.element)
    expect(wrapper.emitted('hide')).toHaveLength(1)
  })

  test('removes positioning listeners when a paginated dropdown closes', async () => {
    const add = vi.spyOn(window, 'addEventListener')
    const remove = vi.spyOn(window, 'removeEventListener')
    const wrapper = await mountComponent({
      fixedItems: true,
      fetchOnOpen: true,
    })
    await wrapper.get('.dropdown__selected').trigger('click')
    await flushPromises()
    const positions = add.mock.calls.filter(([type]) =>
      ['scroll', 'resize'].includes(type)
    )
    expect(positions).toHaveLength(2)
    await new DOMWrapper(document.body).trigger('keydown', { key: 'Escape' })
    for (const [type, listener] of positions) {
      expect(
        remove.mock.calls.some(
          ([removedType, removedListener]) =>
            removedType === type && removedListener === listener
        )
      ).toBe(true)
    }
    add.mockRestore()
    remove.mockRestore()
  })
})
