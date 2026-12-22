import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createAnnouncer } from '@baserow/modules/core/utils/announcement'
import { GridViewType } from '@baserow/modules/database/viewTypes'
import ViewSearchContext from '@baserow/modules/database/components/view/ViewSearchContext'

describe('Search announcements', () => {
  let wrapper, dispatch, getters, messages, unregister
  beforeEach(() => {
    vi.useFakeTimers()
    const announcer = createAnnouncer()
    messages = { status: '', alert: '' }
    unregister = announcer.register(messages, null)
    getters = {
      'page/view/grid/getCount': 2,
      'page/view/grid/getAllRows': [{ _: { fieldSearchMatches: ['1', '2'] } }],
      'page/view/grid/isHidingRowsNotMatchingSearch': true,
    }
    dispatch = vi.fn((_, { hideRowsNotMatchingSearch }) => {
      getters['page/view/grid/isHidingRowsNotMatchingSearch'] =
        hideRowsNotMatchingSearch
    })
    const t = (key, params) => (params ? key + ' ' + params.count : key)
    const grid = new GridViewType({ app: { $i18n: { t } } })
    wrapper = mount(ViewSearchContext, {
      props: {
        view: { id: 1, type: 'grid', _: {} },
        fields: [],
        storePrefix: 'page/',
        readOnly: false,
      },
      global: {
        mocks: {
          $store: { getters, dispatch },
          $announcer: announcer,
          $t: t,
          $registry: { get: () => grid },
        },
        stubs: {
          Context: { template: '<div><slot /></div>' },
          FormInput: true,
          SwitchInput: true,
        },
      },
    })
  })
  afterEach(() => {
    wrapper.unmount()
    unregister()
    vi.useRealTimers()
  })

  const type = (value) =>
    wrapper
      .getComponent({ name: 'FormInput' })
      .vm.$emit('update:modelValue', value)
  const complete = (index) => wrapper.emitted('refresh')[index][0].onSuccess()

  test('new input invalidates both late responses and a result already queued for speech', async () => {
    type('d')
    await vi.advanceTimersByTimeAsync(400)
    type('de')
    complete(0)
    await vi.advanceTimersByTimeAsync(400)
    expect(messages.status).toBe('')
    complete(1)
    type('design')
    await vi.advanceTimersByTimeAsync(400)
    expect(messages.status).toBe('')
    getters['page/view/grid/getCount'] = 0
    complete(2)
    await vi.advanceTimersByTimeAsync(60)
    expect(messages.status).toBe('viewSearchContext.results 0')
  })

  test('clearing immediately after switching modes fetches the hidden rows exactly once', async () => {
    const toggle = wrapper.getComponent({ name: 'SwitchInput' })
    toggle.vm.$emit('update:modelValue', false)
    toggle.vm.$emit('input', false)
    await wrapper.vm.setActiveSearchTerm('')
    expect(dispatch).toHaveBeenCalledOnce()
    expect(dispatch).toHaveBeenCalledWith(
      'page/view/grid/updateSearch',
      expect.objectContaining({
        activeSearchTerm: '',
        hideRowsNotMatchingSearch: false,
        refreshMatchesOnClient: false,
      })
    )
    complete(0)
    await vi.advanceTimersByTimeAsync(500)
    expect(wrapper.emitted('refresh')).toHaveLength(1)
    expect(wrapper.emitted('search-changed')).toEqual([['']])
    expect(messages.status).toBe('viewSearchContext.results 2')

    type('de')
    await vi.advanceTimersByTimeAsync(20)
    expect(dispatch).toHaveBeenCalledTimes(2)
    type('design')
    await vi.advanceTimersByTimeAsync(500)
    expect(wrapper.emitted('refresh')).toHaveLength(1)
    expect(messages.status).toBe('viewSearchContext.loadedResults 1')
  })

  test('does not count a filtered subset while the unfiltered rows are still loading', async () => {
    const toggle = wrapper.getComponent({ name: 'SwitchInput' })
    toggle.vm.$emit('update:modelValue', false)
    toggle.vm.$emit('input', false)
    await vi.advanceTimersByTimeAsync(400)
    type('next')
    await vi.advanceTimersByTimeAsync(500)
    complete(0)
    await vi.advanceTimersByTimeAsync(60)
    expect(messages.status).toBe('')
    complete(1)
    await vi.advanceTimersByTimeAsync(60)
    expect(messages.status).toBe('viewSearchContext.loadedResults 1')
  })

  test('ignores a stale response when the view changes', async () => {
    await wrapper.vm.setActiveSearchTerm('old')
    await wrapper.setProps({ view: { id: 2, type: 'grid', _: {} } })
    complete(0)
    await vi.advanceTimersByTimeAsync(500)
    expect(messages.status).toBe('')
  })
})
