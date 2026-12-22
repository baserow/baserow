import { DOMWrapper, flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import ViewSearch from '@baserow/modules/database/components/view/ViewSearch'

describe('View toolbar', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.useRealTimers()
    await testApp.afterEach()
  })

  test('clearing during typing refreshes once and returns focus to Search', async () => {
    const wrapper = await testApp.mount(ViewSearch, {
      props: {
        view: { type: 'grid', _: { loading: false } },
        fields: [],
        storePrefix: 'page/',
      },
    })
    const search = wrapper.get('button.header__filter-link')
    expect(search.attributes()).toMatchObject({
      type: 'button',
      'aria-label': 'action.search',
    })
    await search.trigger('click')
    await flushPromises()
    const input = new DOMWrapper(document.body).get(
      '.header__search-form input'
    )
    vi.useFakeTimers()
    await input.setValue('Alice')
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
})
