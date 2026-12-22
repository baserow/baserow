import { DOMWrapper, flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import ViewSearch from '@baserow/modules/database/components/view/ViewSearch'

describe('View toolbar', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    vi.useRealTimers()
    await testApp.afterEach()
  })

  async function openSearch(props = {}) {
    const wrapper = await testApp.mount(ViewSearch, {
      props: {
        view: { type: 'grid', _: { loading: false } },
        fields: [],
        storePrefix: 'page/',
        ...props,
      },
    })
    const search = wrapper.get('button.header__filter-link')
    expect(search.attributes()).toMatchObject({
      type: 'button',
      'aria-label': 'action.search',
    })
    await search.trigger('click')
    await flushPromises()
    const context = new DOMWrapper(document.body)
    const type = (value) =>
      context.get('.header__search-form input').setValue(value)
    const toggle = () => context.get('.context__form .switch').trigger('click')
    vi.useFakeTimers()
    return { wrapper, search, type, toggle }
  }

  test('clearing during typing refreshes once and returns focus to Search', async () => {
    const { wrapper, search, type } = await openSearch()
    await type('Alice')
    const clear = wrapper.get('button.header__search-clear')
    expect(clear.attributes()).toMatchObject({
      type: 'button',
      'aria-label': 'viewSearch.clearSearch',
    })
    clear.element.focus()
    await clear.trigger('click')
    await vi.advanceTimersByTimeAsync(500)
    expect(wrapper.emitted('refresh')).toEqual([
      [expect.objectContaining({ activeSearchTerm: '' })],
    ])
    expect(search.text()).toBe('')
    expect(document.activeElement).toBe(search.element)
  })

  test('clearing just after showing all rows still restores server-filtered rows', async () => {
    const { wrapper, type, toggle } = await openSearch()
    await type('Alice')
    await vi.advanceTimersByTimeAsync(400)
    await toggle()
    await wrapper.get('button.header__search-clear').trigger('click')
    await vi.advanceTimersByTimeAsync(500)
    expect(
      wrapper.emitted('refresh').map(([event]) => event.activeSearchTerm)
    ).toEqual(['Alice', ''])
  })

  test('typing after switching to local search only refreshes the server once', async () => {
    const { wrapper, type, toggle } = await openSearch()
    const dispatch = vi.spyOn(testApp.store, 'dispatch')
    await toggle()
    await type('Bob')
    await vi.advanceTimersByTimeAsync(500)
    await type('Bill')
    await vi.advanceTimersByTimeAsync(500)
    const searches = dispatch.mock.calls.filter(
      ([name]) => name === 'page/view/grid/updateSearch'
    )
    expect(
      searches.map(([, { activeSearchTerm, refreshMatchesOnClient }]) => [
        activeSearchTerm,
        refreshMatchesOnClient,
      ])
    ).toEqual([
      ['Bob', false],
      ['Bill', true],
    ])
    expect(wrapper.emitted('refresh')).toHaveLength(1)
  })

  test('unmounting drops the pending search', async () => {
    const { wrapper, type } = await openSearch()
    const dispatch = vi.spyOn(testApp.store, 'dispatch')
    await type('Alice')
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(500)
    expect(dispatch).not.toHaveBeenCalledWith(
      'page/view/grid/updateSearch',
      expect.anything()
    )
  })

  test('read-only search immediately delegates to the parent', async () => {
    const { wrapper, type } = await openSearch({
      readOnly: true,
      storePrefix: '',
    })
    await type('Alice')
    expect(wrapper.emitted('refresh')).toEqual([
      [{ activeSearchTerm: 'Alice' }],
    ])
  })
})
