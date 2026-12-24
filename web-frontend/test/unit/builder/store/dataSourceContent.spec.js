import MockAdapter from 'axios-mock-adapter'
import { createRace, everyOrder } from '@baserow/test/helpers/raceHarness'

describe('dataSourceContent store', () => {
  let client
  let mock
  let store

  beforeEach(() => {
    const nuxtApp = useNuxtApp()
    client = nuxtApp.$client
    store = nuxtApp.$store
    mock = new MockAdapter(client, { onNoMatch: 'throwException' })
  })

  afterEach(() => {
    mock.restore()
    vi.useRealTimers()
  })

  test('dispatches preview content through the builder-scoped URL', async () => {
    const builder = { id: 123, _: { selected: false } }
    const page = { id: 42, _: {}, contents: {} }
    store.commit('application/SET_ITEMS', [builder])
    store.commit('application/SET_SELECTED', builder)
    await store.dispatch('publicBuilder/setPageMode', 'preview')
    mock
      .onPost('builder/preview/123/pages/42/dispatch-data-sources/', {
        metadata: { page_parameter: 'value' },
      })
      .replyOnce(200, {})

    await store.dispatch('dataSourceContent/fetchPageDataSourceContent', {
      page,
      data: { page_parameter: 'value' },
      mode: 'preview',
    })

    expect(mock.history.post).toHaveLength(1)
  })

  /**
   * Makes the next page dispatch requests wait until the returned `answer` is
   * called with the `[status, data]` reply for the given request index.
   */
  const deferPageDispatches = (url, count) => {
    const answers = []
    for (let i = 0; i < count; i++) {
      mock.onPost(url).replyOnce(
        () =>
          new Promise((resolve) => {
            answers[i] = resolve
          })
      )
    }
    return (index, reply) => answers[index](reply)
  }

  describe('the latest request of each data source wins', () => {
    let page
    let race

    beforeEach(() => {
      page = { id: 49, _: {}, contents: {} }
      race = createRace()
      // The page dispatch replies are held by the `id` they were made for.
      mock
        .onPost('builder/page/49/dispatch-data-sources/')
        .reply(({ data }) => {
          const { id } = JSON.parse(data).metadata.page_parameter
          return race.hold(`page fetch ${id}`, [
            200,
            {
              1: { from: `page fetch ${id}` },
              2: { from: `page fetch ${id}` },
            },
          ])
        })
      mock
        .onPost('builder/data-source/1/dispatch/')
        .reply(() => race.hold('refresh', [200, { from: 'refresh' }]))
    })

    const fetchPage = (id) =>
      store.dispatch('dataSourceContent/fetchPageDataSourceContent', {
        page,
        data: { page_parameter: { id } },
      })
    const refresh = () =>
      store.dispatch('dataSourceContent/fetchPageDataSourceContentById', {
        page,
        dataSourceId: 1,
        dispatchContext: {},
        replace: true,
      })

    test.each(everyOrder(['page fetch 1', 'page fetch 2']))(
      'an older page fetch does not overwrite a newer one: %s',
      async (_, order) => {
        const fetches = Promise.all([fetchPage(1), fetchPage(2)])
        await race.releaseInOrder(order)
        await fetches

        expect(page.contents).toEqual({
          1: { from: 'page fetch 2' },
          2: { from: 'page fetch 2' },
        })
        expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
      }
    )

    test.each(everyOrder(['page fetch 1', 'refresh']))(
      'an older page fetch does not overwrite a refreshed data source: %s',
      async (_, order) => {
        const fetches = Promise.all([fetchPage(1), refresh()])
        await vi.waitFor(() => expect(mock.history.post).toHaveLength(2))

        expect(store.getters['dataSourceContent/getLoading'](page)).toBe(true)
        await race.releaseInOrder(order)
        await fetches

        expect(page.contents).toEqual({
          1: { from: 'refresh' },
          2: { from: 'page fetch 1' },
        })
        expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
      }
    )

    test.each(everyOrder(['refresh', 'page fetch 1']))(
      'a newer page fetch overwrites a refreshed data source: %s',
      async (_, order) => {
        const fetches = Promise.all([refresh(), fetchPage(1)])
        await race.releaseInOrder(order)
        await fetches

        expect(page.contents).toEqual({
          1: { from: 'page fetch 1' },
          2: { from: 'page fetch 1' },
        })
        expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
      }
    )

    test('a cancelled page fetch writes nothing and fails silently', async () => {
      await store.dispatch('publicBuilder/setPageMode', 'public')
      mock
        .onPost('builder/domains/published/page/49/dispatch-data-sources/')
        .reply(() => race.hold('page fetch 1', [200, { 1: { id: 1 } }]))
      const controller = new AbortController()
      const fetch = store.dispatch(
        'dataSourceContent/fetchPageDataSourceContent',
        {
          page,
          data: { page_parameter: { id: 1 } },
          mode: 'public',
          signal: controller.signal,
        }
      )
      await vi.waitFor(() => expect(mock.history.post).toHaveLength(1))
      controller.abort()
      await race.releaseInOrder(['page fetch 1'])

      expect(await fetch).toEqual([])
      expect(page.contents).toEqual({})
      expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
      expect(store.getters['builderToast/all']).toEqual([])
    })
  })

  test('a late error of an older fetch does not clear the page content', async () => {
    const page = { id: 48, _: {}, contents: {} }
    const answer = deferPageDispatches(
      'builder/page/48/dispatch-data-sources/',
      2
    )
    const fetch = (id) =>
      store.dispatch('dataSourceContent/fetchPageDataSourceContent', {
        page,
        data: { page_parameter: { id } },
      })

    const first = fetch(1)
    const second = fetch(2)
    await vi.waitFor(() => expect(mock.history.post).toHaveLength(2))

    answer(1, [200, { 1: { id: 2 } }])
    await second
    answer(0, [500, {}])

    expect(await first).toEqual([])
    expect(page.contents).toEqual({ 1: { id: 2 } })
    expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
  })

  test('a refused refresh clears the page content, ends loading and the next one loads', async () => {
    vi.useFakeTimers()
    await store.dispatch('publicBuilder/setPageMode', 'public')
    const page = { id: 43, _: {}, contents: { 1: { name: 'Table' } } }
    const url = 'builder/domains/published/page/43/dispatch-data-sources/'
    const throttled = [429, { detail: 'Request was throttled.' }]
    mock.onPost(url).replyOnce(...throttled)
    mock.onPost(url).replyOnce(200, { 1: { name: 'Chair' } })
    mock
      .onPost('builder/domains/published/data-source/1/dispatch/')
      .replyOnce(...throttled)
    const refresh = async () => {
      store.dispatch('dataSourceContent/debouncedFetchPageDataSourceContent', {
        page,
        data: { page_parameter: { q: 'chair' } },
        mode: 'public',
      })
      await vi.runAllTimersAsync()
    }

    await refresh()

    expect(page.contents).toEqual({})
    expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
    expect(store.getters['builderToast/all']).toMatchObject([
      { type: 'error', title: 'builderToast.defaultTitle' },
    ])

    await refresh()

    expect(page.contents).toEqual({ 1: { name: 'Chair' } })

    await expect(
      store.dispatch('dataSourceContent/fetchPageDataSourceContentById', {
        page,
        dataSourceId: 1,
        dispatchContext: {},
        mode: 'public',
        replace: true,
      })
    ).rejects.toThrow()

    expect(page.contents).toEqual({})
    expect(store.getters['dataSourceContent/getLoading'](page)).toBe(false)
  })

  test('a held page fetches its content once, with the last data, when released', async () => {
    vi.useFakeTimers()
    const page = { id: 44, _: {}, contents: {} }
    mock.onPost('builder/page/44/dispatch-data-sources/').reply(200, {})

    await store.dispatch('dataSourceContent/holdPageDataSourceContentFetch', {
      page,
    })
    store.dispatch('dataSourceContent/debouncedFetchPageDataSourceContent', {
      page,
      data: { page_parameter: { id: 1 } },
    })
    store.dispatch('dataSourceContent/debouncedFetchPageDataSourceContent', {
      page,
      data: { page_parameter: { id: 2 } },
    })
    await vi.runAllTimersAsync()

    expect(mock.history.post).toHaveLength(0)

    await store.dispatch(
      'dataSourceContent/releasePageDataSourceContentFetch',
      { page }
    )
    await vi.runAllTimersAsync()

    expect(mock.history.post).toHaveLength(1)
    expect(JSON.parse(mock.history.post[0].data)).toEqual({
      metadata: { page_parameter: { id: 2 } },
    })
  })

  test('a held page with no fetch asked for fetches nothing when released', async () => {
    vi.useFakeTimers()
    const page = { id: 45, _: {}, contents: {} }
    mock.onPost('builder/page/45/dispatch-data-sources/').reply(200, {})

    await store.dispatch('dataSourceContent/holdPageDataSourceContentFetch', {
      page,
    })
    await store.dispatch(
      'dataSourceContent/releasePageDataSourceContentFetch',
      { page }
    )
    await vi.runAllTimersAsync()

    expect(mock.history.post).toHaveLength(0)

    store.dispatch('dataSourceContent/debouncedFetchPageDataSourceContent', {
      page,
      data: {},
    })
    await vi.runAllTimersAsync()

    expect(mock.history.post).toHaveLength(1)
  })

  test('releasing a page that was never held does nothing', async () => {
    vi.useFakeTimers()
    const page = { id: 46, _: {}, contents: {} }

    await store.dispatch(
      'dataSourceContent/releasePageDataSourceContentFetch',
      { page }
    )
    await vi.runAllTimersAsync()

    expect(mock.history.post).toHaveLength(0)
  })
})
