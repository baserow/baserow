import { mountSuspended } from '@nuxt/test-utils/runtime'
import { nextTick, reactive } from 'vue'
import { vi } from 'vitest'

import PageEditorContent from '@baserow/modules/builder/components/PageEditorContent'

const mountEditor = async (page, { loading = false, builder = null } = {}) => {
  const sharedPage = {
    id: 2,
    shared: true,
    _: { dataSourceLoading: false, dataSourceFetched: true },
    dataSources: [],
  }
  builder ??= {
    id: 1,
    pages: [sharedPage, page],
    theme: {},
  }

  return await mountSuspended(PageEditorContent, {
    props: {
      workspace: { id: 1 },
      builder,
      page,
      loading,
    },
    global: {
      stubs: {
        PageHeader: true,
        PagePreview: {
          inject: ['applicationContext'],
          template:
            '<div data-test-id="page-preview">{{ applicationContext.dataScope.includeTargetElement }}</div>',
        },
        PageSidePanels: true,
        SkeletonBlock: true,
      },
    },
  })
}

describe('PageEditorContent', () => {
  test('waits for data sources before rendering the page preview', async () => {
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: true, dataSourceFetched: false },
      dataSources: [],
    })

    const wrapper = await mountEditor(page)

    expect(wrapper.find('[data-test-id="page-preview"]').exists()).toBe(false)

    page._.dataSourceLoading = false
    page._.dataSourceFetched = true
    await nextTick()

    expect(wrapper.find('[data-test-id="page-preview"]').exists()).toBe(true)
    expect(wrapper.find('[data-test-id="page-preview"]').text()).toBe('false')
    wrapper.unmount()
  })

  test('keeps the page preview mounted while data sources change', async () => {
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: false, dataSourceFetched: true },
      dataSources: [],
    })

    const wrapper = await mountEditor(page)
    const preview = wrapper.find('[data-test-id="page-preview"]')
    expect(preview.exists()).toBe(true)

    // Creating, updating or moving a data source toggles the loading flag.
    page._.dataSourceLoading = true
    await nextTick()

    expect(wrapper.find('[data-test-id="page-preview"]').element).toBe(
      preview.element
    )
    wrapper.unmount()
  })

  test('fetches the content again when a data source changes, not when it is tested', async () => {
    const dataSource = {
      id: 1,
      type: 'http_get',
      url: { formula: "'https://a.test'" },
      schema: null,
      sample_data: null,
    }
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: false, dataSourceFetched: true },
      dataSources: [dataSource],
    })
    const fetchAction = 'dataSourceContent/debouncedFetchPageDataSourceContent'
    const { $store } = useNuxtApp()
    const originalDispatch = $store.dispatch.bind($store)
    // The fetch itself is left out: it would send a request once the test is
    // over.
    const dispatch = vi
      .spyOn($store, 'dispatch')
      .mockImplementation((action, ...args) =>
        action === fetchAction ? undefined : originalDispatch(action, ...args)
      )
    const fetchCalls = () =>
      dispatch.mock.calls.filter(([action]) => action === fetchAction).length

    const wrapper = await mountEditor(page)
    const callsAfterMount = fetchCalls()

    // A test stores the sample data and the schema built from it.
    page.dataSources[0].sample_data = { data: { name: 'Ada' } }
    page.dataSources[0].schema = { type: 'object', properties: {} }
    await nextTick()
    expect(fetchCalls()).toBe(callsAfterMount)

    page.dataSources[0].url.formula = "'https://b.test'"
    await nextTick()
    expect(fetchCalls()).toBe(callsAfterMount + 1)

    dispatch.mockRestore()
    wrapper.unmount()
  })

  test('does not fetch the content while the page loads', async () => {
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: true, dataSourceFetched: false },
      dataSources: [],
    })
    const fetchAction = 'dataSourceContent/debouncedFetchPageDataSourceContent'
    const { $store } = useNuxtApp()
    const originalDispatch = $store.dispatch.bind($store)
    // The fetch itself is left out: it would send a request once the test is
    // over.
    const dispatch = vi
      .spyOn($store, 'dispatch')
      .mockImplementation((action, ...args) =>
        action === fetchAction ? undefined : originalDispatch(action, ...args)
      )
    const fetchCalls = () =>
      dispatch.mock.calls.filter(([action]) => action === fetchAction).length

    const wrapper = await mountEditor(page, { loading: true })
    const callsAfterMount = fetchCalls()

    // The data sources arrive as `dataSource/fetch` stores them. The page load
    // fetches their content itself.
    page.dataSources.push({
      id: 1,
      type: 'http_get',
      url: { formula: "'https://a.test'" },
      schema: null,
      sample_data: null,
    })
    page._.dataSourceFetched = true
    page._.dataSourceLoading = false
    await nextTick()
    expect(fetchCalls()).toBe(callsAfterMount)

    // The skipped fetch isn't sent once the page has loaded.
    await wrapper.setProps({ loading: false })
    await nextTick()
    expect(fetchCalls()).toBe(callsAfterMount)

    page.dataSources[0].url.formula = "'https://b.test'"
    await nextTick()
    expect(fetchCalls()).toBe(callsAfterMount + 1)

    dispatch.mockRestore()
    wrapper.unmount()
  })

  test('does not fetch the content when the shared data sources or the dispatch context change while the page loads', async () => {
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: false, dataSourceFetched: true },
      dataSources: [],
    })
    const sharedPage = reactive({
      id: 2,
      shared: true,
      _: { dataSourceLoading: true, dataSourceFetched: false },
      dataSources: [],
    })
    const builder = reactive({
      id: 1,
      pages: [sharedPage, page],
      theme: {},
    })
    const fetchAction = 'dataSourceContent/debouncedFetchPageDataSourceContent'
    const { $store } = useNuxtApp()
    const originalDispatch = $store.dispatch.bind($store)
    // The fetch itself is left out: it would send a request once the test is
    // over.
    const dispatch = vi
      .spyOn($store, 'dispatch')
      .mockImplementation((action, ...args) =>
        action === fetchAction ? undefined : originalDispatch(action, ...args)
      )
    const fetchCalls = (fetchedPage) =>
      dispatch.mock.calls.filter(
        ([action, payload]) =>
          action === fetchAction && payload.page.id === fetchedPage.id
      ).length
    // The user is part of the dispatch context of the page and of the shared
    // page.
    const setUser = (id) => {
      $store.commit('userSourceUser/SET_USER_DATA', {
        application: builder,
        data: { id },
      })
      $store.commit('userSourceUser/SET_AUTHENTICATED', {
        application: builder,
        authenticated: true,
      })
    }

    const wrapper = await mountEditor(page, { loading: true, builder })
    dispatch.mockClear()

    // The shared data sources arrive as `dataSource/fetch` stores them.
    sharedPage.dataSources.push({
      id: 2,
      type: 'http_get',
      url: { formula: "'https://a.test'" },
      schema: null,
      sample_data: null,
    })
    sharedPage._.dataSourceFetched = true
    sharedPage._.dataSourceLoading = false
    await nextTick()
    expect(fetchCalls(sharedPage)).toBe(0)

    // The page parameters get their editor values.
    await $store.dispatch('pageParameter/setParameter', {
      page,
      name: 'id',
      value: 1,
    })
    await nextTick()
    expect(fetchCalls(page)).toBe(0)

    setUser(1)
    await nextTick()
    expect(fetchCalls(page)).toBe(0)
    expect(fetchCalls(sharedPage)).toBe(0)

    // The skipped fetches aren't sent once the page has loaded.
    await wrapper.setProps({ loading: false })
    await nextTick()
    expect(fetchCalls(page)).toBe(0)
    expect(fetchCalls(sharedPage)).toBe(0)

    sharedPage.dataSources[0].url.formula = "'https://b.test'"
    await nextTick()
    expect(fetchCalls(page)).toBe(0)
    expect(fetchCalls(sharedPage)).toBe(1)

    await $store.dispatch('pageParameter/setParameter', {
      page,
      name: 'id',
      value: 2,
    })
    await nextTick()
    expect(fetchCalls(page)).toBe(1)
    expect(fetchCalls(sharedPage)).toBe(1)

    setUser(2)
    await nextTick()
    expect(fetchCalls(page)).toBe(2)
    expect(fetchCalls(sharedPage)).toBe(2)

    dispatch.mockRestore()
    wrapper.unmount()
  })
})
