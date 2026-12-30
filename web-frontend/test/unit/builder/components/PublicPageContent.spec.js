import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  onTestFinished,
  test,
  vi,
} from 'vitest'

import PublicPageContent from '@baserow/modules/builder/components/PublicPageContent'
import { ElementType } from '@baserow/modules/builder/elementTypes'
import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import { BaserowPlugin } from '@baserow/modules/core/plugins'
import { inject, reactive, unref } from 'vue'
import MockAdapter from 'axios-mock-adapter'
import BuilderPageModalContent from '@baserow/modules/builder/components/page/BuilderPageModalContent'
import { Event } from '@baserow/modules/builder/eventTypes'
import { createRace, everyOrder } from '@baserow/test/helpers/raceHarness'

class PageLanguagePlugin extends BaserowPlugin {
  static getType() {
    return 'page-language-test'
  }

  getBuilderApplicationHeaderAddition() {
    return { htmlAttrs: { lang: 'fr-CA' } }
  }
}

class ResponsiveStyleElementType extends ElementType {
  static getType() {
    return 'responsive-style-test'
  }

  getPublicResponsiveStyles(builder) {
    return `@media (max-width: ${builder.breakpoints.mobile}px) { .responsive-style-test { display: none; } }`
  }
}

describe('PublicPageContent', () => {
  let wrapper = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  const mountPage = async () => {
    const page = {
      id: 1,
      name: 'Public page',
      path: '/',
      shared: false,
      graph: {},
      elements: [],
      elementMap: {},
      orderedElements: [],
      query_params: [],
      visibility: 'all',
    }
    const sharedPage = {
      ...page,
      id: 2,
      shared: true,
    }
    const builder = {
      id: 1,
      breakpoints: { mobile: 640, tablet: 1024 },
      theme: {},
      pages: [page, sharedPage],
      user_sources: [],
      login_page_id: null,
      scripts: [],
      custom_code: { css: '', js: '' },
    }

    wrapper = await mountSuspended(PublicPageContent, {
      props: {
        workspace: { id: 1 },
        builder,
        page,
        params: {},
        path: '/',
        mode: 'public',
      },
      global: {
        stubs: {
          BuilderToasts: true,
          PageContent: true,
          RecursiveWrapper: {
            inject: ['applicationContext'],
            template:
              '<div data-test-id="root-scope">{{ applicationContext.dataScope.includeTargetElement }}<slot /></div>',
          },
        },
      },
    })
    await flushPromises()
  }

  test('adds element responsive styles and provides the root data scope', async () => {
    const { $registry } = useNuxtApp()
    $registry.register('element', new ResponsiveStyleElementType())
    onTestFinished(() =>
      $registry.unregister('element', ResponsiveStyleElementType.getType())
    )
    await mountPage()

    await vi.waitFor(() =>
      expect(document.head.textContent).toContain(
        '@media (max-width: 640px) { .responsive-style-test'
      )
    )
    expect(wrapper.find('[data-test-id="root-scope"]').text()).toBe('false')
  })

  test('a published app overrides the document language until unmounted', async () => {
    const { $registry, $i18n } = useNuxtApp()
    const originalLocale = $i18n.locale.value
    $registry.register('plugin', new PageLanguagePlugin())
    onTestFinished(() => {
      $registry.unregister('plugin', PageLanguagePlugin.getType())
      $i18n.locale.value = originalLocale
    })

    await mountPage()
    await vi.waitFor(() => expect(document.documentElement.lang).toBe('fr-CA'))

    $i18n.locale.value = 'de'
    await wrapper.setProps({
      page: { ...wrapper.props('page'), name: 'Next page' },
    })
    await vi.waitFor(() => expect(document.title).toBe('Next page'))
    expect(document.documentElement.lang).toBe('fr-CA')

    wrapper.unmount()
    wrapper = null
    await vi.waitFor(() => expect(document.documentElement.lang).toBe('de'))
  })
})

// The test app is served on the editor's hostname, like a default install.
describe('PublicPageContent Preview security notice', () => {
  let wrapper = null
  let publicConfig
  let original

  beforeEach(() => {
    publicConfig = useRuntimeConfig().public
    original = {
      builderPreviewUrl: publicConfig.builderPreviewUrl,
      publicWebFrontendUrl: publicConfig.publicWebFrontendUrl,
      builderDangerousRelaxPreviewSecurity:
        publicConfig.builderDangerousRelaxPreviewSecurity,
    }
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    Object.assign(publicConfig, original)
  })

  const embed = { id: 10, type: 'iframe', source_type: 'embed' }
  const urlIFrame = { id: 11, type: 'iframe', source_type: 'url' }

  const mountPage = async ({
    mode = 'preview',
    builderPreviewUrl = 'https://editor.example.com:3001',
    relaxed = false,
    untrustedContent = false,
    elements = [],
    sharedElements = [],
  }) => {
    Object.assign(publicConfig, {
      builderPreviewUrl,
      publicWebFrontendUrl: 'https://editor.example.com',
      builderDangerousRelaxPreviewSecurity: relaxed,
    })
    const page = {
      id: 1,
      name: 'Page',
      path: '/',
      shared: false,
      graph: {},
      elements: [],
      elementMap: {},
      orderedElements: elements,
      query_params: [],
      visibility: 'all',
    }
    const sharedPage = {
      ...page,
      id: 2,
      shared: true,
      orderedElements: sharedElements,
    }
    const builder = {
      id: 1,
      breakpoints: { mobile: 640, tablet: 1024 },
      theme: {},
      pages: [page, sharedPage],
      user_sources: [],
      login_page_id: null,
      scripts: [],
      untrusted_content: untrustedContent,
      custom_code: { css: '', js: '' },
    }

    wrapper = await mountSuspended(PublicPageContent, {
      props: {
        workspace: { id: 1 },
        builder,
        page,
        params: {},
        path: '/',
        mode,
      },
      global: {
        stubs: { BuilderToasts: true, PageContent: true },
      },
    })
    await flushPromises()
    return wrapper.find('.preview-security-notice').exists()
  }

  test('is shown in Preview on the editor hostname when the page has author code', async () => {
    expect(await mountPage({ elements: [embed] })).toBe(true)
  })

  test('is shown when the shared page has author code', async () => {
    expect(await mountPage({ sharedElements: [embed] })).toBe(true)
  })

  test.each([false, true])(
    'shows the untrusted content notice even when domain restrictions are relaxed: %s',
    async (relaxed) => {
      expect(await mountPage({ untrustedContent: true, relaxed })).toBe(true)
      expect(wrapper.text()).toContain('previewSecurityNotice.untrustedSummary')
      expect(wrapper.text()).not.toContain('previewSecurityNotice.summary')
    }
  )

  test.each([
    ['the page has no author code', { elements: [urlIFrame] }],
    [
      'the instance relaxes Preview security',
      { elements: [embed], relaxed: true },
    ],
    ['the application is published', { elements: [embed], mode: 'public' }],
  ])('is hidden when %s', async (_, options) => {
    expect(await mountPage(options)).toBe(false)
  })
})

describe('PublicPageContent page modal', () => {
  let wrapper = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.restoreAllMocks()
  })

  const makePage = (id, path, extra = {}) => ({
    id,
    name: `Page ${id}`,
    path,
    shared: false,
    order: id,
    graph: {},
    elements: [],
    elementMap: {},
    orderedElements: [],
    path_params: [],
    query_params: [],
    visibility: 'all',
    ...extra,
  })

  const mountWithModal = async ({ stubContent = true } = {}) => {
    const page = makePage(1, '/')
    const rowPage = makePage(2, '/rows/:id', {
      path_params: [{ name: 'id', type: 'numeric' }],
      query_params: [{ name: 'tab', type: 'text' }],
      elementMap: { 20: { id: 20, type: 'heading', parent_element_id: null } },
    })
    const sharedPage = makePage(3, '__shared__', { shared: true })
    const builder = {
      id: 1,
      breakpoints: { mobile: 640, tablet: 1024 },
      theme: {},
      pages: [page, rowPage, sharedPage],
      user_sources: [],
      login_page_id: null,
      scripts: [],
      custom_code: { css: '', js: '' },
    }

    const { $store } = useNuxtApp()
    const dispatch = $store.dispatch.bind($store)
    const dispatchSpy = vi
      .spyOn($store, 'dispatch')
      .mockImplementation((action, payload) =>
        action.endsWith('/fetchPublished') ||
        action.startsWith('dataSourceContent/')
          ? Promise.resolve()
          : dispatch(action, payload)
      )
    vi.spyOn(DataProviderType, 'initAll').mockResolvedValue()

    let controller = null
    // What the elements of the page displayed in the modal reach it with.
    const modalPageControllers = []
    const contentStubs = stubContent
      ? {
          BuilderPageModalContent: {
            props: ['page', 'pageParamsValue'],
            template:
              '<div class="modal-content-stub">{{ page.id }} {{ JSON.stringify(pageParamsValue) }}</div>',
          },
        }
      : {
          PageElement: {
            setup() {
              modalPageControllers.push({
                applicationContext: unref(inject('applicationContext')),
                builderPageModal: inject('builderPageModal'),
              })
            },
            template: '<div class="modal-element-stub" />',
          },
        }
    wrapper = await mountSuspended(PublicPageContent, {
      props: {
        workspace: { id: 1 },
        builder,
        page,
        params: {},
        path: '/',
        mode: 'public',
      },
      global: {
        stubs: {
          // Any component of the page can reach the modal: the toasts are one.
          BuilderToasts: {
            setup() {
              controller = inject('builderPageModal')
            },
            template: '<div />',
          },
          PageContent: true,
          ABModal: {
            props: ['open'],
            template: '<div v-if="open" class="modal-stub"><slot /></div>',
          },
          ...contentStubs,
        },
      },
    })
    await flushPromises()
    return { controller, dispatchSpy, rowPage, page, modalPageControllers }
  }

  test('displays the page a URL leads to with the parameters of the URL', async () => {
    const { controller, dispatchSpy, rowPage } = await mountWithModal()

    // Resolves only once the modal closes.
    controller.open('/rows/12?tab=details')
    await flushPromises()

    expect(dispatchSpy).toHaveBeenCalledWith('element/fetchPublished', {
      builder: expect.objectContaining({ id: 1 }),
      page: rowPage,
      signal: expect.any(AbortSignal),
    })
    expect(DataProviderType.initAll).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        page: rowPage,
        pageParamsValue: { id: '12', tab: 'details' },
      })
    )
    expect(wrapper.find('.modal-content-stub').text()).toBe(
      '2 {"tab":"details","id":"12"}'
    )
  })

  test('lets what opened it wait until it closes, without refreshing the page underneath', async () => {
    const { controller, dispatchSpy } = await mountWithModal()
    const onShown = vi.fn()
    const closed = vi.fn()
    controller.open('/rows/12', { onShown }).then(closed)
    await flushPromises()
    dispatchSpy.mockClear()

    expect(onShown).toHaveBeenCalled()
    expect(closed).not.toHaveBeenCalled()

    controller.close()
    await flushPromises()

    expect(wrapper.find('.modal-stub').exists()).toBe(false)
    expect(closed).toHaveBeenCalled()
    expect(dispatchSpy).not.toHaveBeenCalledWith(
      'dataSourceContent/debouncedFetchPageDataSourceContent',
      expect.anything()
    )
  })

  test('stops what opened it from going on when the visitor navigates away', async () => {
    const { controller } = await mountWithModal()
    const closed = vi.fn()
    controller.open('/rows/12').then(closed)
    await flushPromises()

    // A link in the modal to the page underneath navigates to it.
    vi.spyOn(wrapper.vm.$router, 'push').mockResolvedValue()
    await controller.open('/?tab=x')
    await flushPromises()

    expect(wrapper.find('.modal-stub').exists()).toBe(false)
    expect(closed).not.toHaveBeenCalled()
  })

  test('navigates instead when the URL leads to the page underneath', async () => {
    const { controller } = await mountWithModal()
    const push = vi.spyOn(wrapper.vm.$router, 'push').mockResolvedValue()

    await controller.open('/?tab=x')
    await flushPromises()

    expect(push).toHaveBeenCalledWith('/?tab=x')
    expect(wrapper.find('.modal-stub').exists()).toBe(false)
  })

  test('keeps what a closed page started from acting on the page opened after it', async () => {
    const { controller, modalPageControllers } = await mountWithModal({
      stubContent: false,
    })
    controller.open('/rows/12')
    await flushPromises()
    const [first] = modalPageControllers

    expect(first.applicationContext.inPageModal).toBe(true)
    expect(first.builderPageModal).toBe(first.applicationContext.pageModal)

    // The visitor closes the page while one of its workflows runs, then opens
    // another one, even at the same URL.
    controller.close()
    controller.open('/rows/12')
    await flushPromises()
    const second = modalPageControllers[1]
    DataProviderType.initAll.mockClear()

    first.applicationContext.pageModal.close()
    await first.applicationContext.pageModal.open('/rows/13')
    await flushPromises()

    expect(DataProviderType.initAll).not.toHaveBeenCalled()
    expect(wrapper.find('.modal-element-stub').exists()).toBe(true)

    second.applicationContext.pageModal.close()
    await flushPromises()

    expect(wrapper.find('.modal-stub').exists()).toBe(false)
  })

  test('closes whatever page it displays when the visitor closes it', async () => {
    const { controller } = await mountWithModal({ stubContent: false })
    controller.open('/rows/12')
    await flushPromises()
    controller.close()
    controller.open('/rows/13')
    await flushPromises()

    controller.close()
    await flushPromises()

    expect(wrapper.find('.modal-stub').exists()).toBe(false)
  })
})

/**
 * Openings of the page modal overlapping each other, with what they start: the
 * requests loading the page and its data sources, the data source fetches the page
 * asks for and its workflows. Whatever the order they answer in, the modal ends up
 * displaying the last opened page, with its parameters and data.
 */
describe('PublicPageContent page modal races', () => {
  let wrapper = null
  let mock = null
  let race = null
  // Names the page requests of the opening being started, as `row <id> page`.
  let opening = null

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    mock?.restore()
    vi.useRealTimers()
  })

  const makePage = (id, path, extra = {}) => ({
    id,
    name: `Page ${id}`,
    path,
    shared: false,
    order: id,
    graph: {},
    elements: [],
    elementMap: {},
    orderedElements: [],
    dataSources: [],
    path_params: [],
    query_params: [],
    visibility: 'all',
    _: {},
    ...extra,
  })

  /**
   * Mounts a page from which another one is opened in the modal. The requests
   * loading that page are held by the race as `row <id> page`, and the dispatch
   * of its data sources as `row <id> data`, where `<id>` is the `id` parameter.
   */
  const mountPage = async () => {
    // Reactive like the builder of the store, so that the modal's page reacts to
    // changes of its parameters.
    const builder = reactive({
      id: 1,
      breakpoints: { mobile: 640, tablet: 1024 },
      theme: {},
      pages: [
        makePage(1, '/'),
        makePage(2, '/rows/:id', {
          path_params: [{ name: 'id', type: 'numeric' }],
        }),
        makePage(3, '__shared__', { shared: true }),
      ],
      user_sources: [],
      login_page_id: null,
      scripts: [],
      custom_code: { css: '', js: '' },
    })
    const [page, rowPage] = builder.pages

    const { $client, $store } = useNuxtApp()
    await $store.dispatch('publicBuilder/setPageMode', 'public')
    race = createRace()
    mock = new MockAdapter($client, { onNoMatch: 'throwException' })
    const published = 'builder/domains/published/page/2'
    ;['elements', 'data_sources', 'workflow_actions'].forEach((path) =>
      mock
        .onGet(`${published}/${path}/`)
        .reply(() => race.hold(`${opening} page`, [200, []]))
    )
    mock.onPost(`${published}/dispatch-data-sources/`).reply(({ data }) => {
      const { id } = JSON.parse(data).metadata.page_parameter
      return race.hold(`row ${id} data`, [200, { 1: { row: id } }])
    })

    let controller = null
    wrapper = await mountSuspended(PublicPageContent, {
      props: {
        workspace: { id: 1 },
        builder,
        page,
        params: {},
        path: '/',
        mode: 'public',
      },
      global: {
        stubs: {
          BuilderToasts: {
            setup() {
              controller = inject('builderPageModal')
            },
            template: '<div />',
          },
          PageContent: true,
          ABModal: {
            props: ['open'],
            template: '<div v-if="open" class="modal-stub"><slot /></div>',
          },
        },
      },
    })
    await flushPromises()

    /**
     * Opens the row page for the given row id, without waiting for anything.
     */
    const openRow = (id) => {
      opening = `row ${id}`
      controller.open(`/rows/${id}`)
    }
    return { builder, controller, rowPage, openRow, store: $store }
  }

  /**
   * The page the modal displays, as `{ id, session }`, or `null`.
   */
  const displayed = () => {
    const content = wrapper.findComponent(BuilderPageModalContent)
    return content.exists()
      ? {
          id: content.props('pageParamsValue').id,
          session: content.props('session'),
        }
      : null
  }

  /**
   * What the visitor gets: the page the modal displays, its parameters and data,
   * and the toasts.
   */
  const finalState = ({ rowPage, store }) => ({
    displayedRow: displayed()?.id,
    parameters: rowPage.parameters,
    contents: rowPage.contents,
    loading: store.getters['dataSourceContent/getLoading'](rowPage),
    toasts: store.getters['builderToast/all'],
  })

  const ROW_2_DISPLAYED = {
    displayedRow: '2',
    parameters: { id: 2 },
    contents: { 1: { row: 2 } },
    loading: false,
    toasts: [],
  }

  const rowOpenings = ['row 1 page', 'row 1 data', 'row 2 page', 'row 2 data']

  test.each(everyOrder(rowOpenings))(
    'opening row 2 while row 1 loads displays row 2: %s',
    async (_, order) => {
      const page = await mountPage()
      page.openRow(1)
      await flushPromises()
      page.openRow(2)

      await race.releaseInOrder(order)

      expect(finalState(page)).toEqual(ROW_2_DISPLAYED)
    }
  )

  test.each(everyOrder(rowOpenings))(
    'closing row 1 while it loads, then opening row 2, displays row 2: %s',
    async (_, order) => {
      const page = await mountPage()
      page.openRow(1)
      await flushPromises()
      page.controller.close()
      page.openRow(2)

      await race.releaseInOrder(order)

      expect(finalState(page)).toEqual(ROW_2_DISPLAYED)
    }
  )

  test.each(everyOrder(['debounce', 'row 2 page', 'row 2 data']))(
    'a data fetch asked for by a closed page does not overwrite the next one: %s',
    async (_, order) => {
      const page = await mountPage()
      page.openRow(1)
      await race.releaseInOrder(['row 1 page', 'row 1 data'])
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })

      // The visitor changes what the data sources of row 1 depend on, then closes
      // it before they're fetched again and opens row 2.
      page.store.dispatch('pageParameter/setParameter', {
        page: page.rowPage,
        name: 'id',
        value: 99,
      })
      await flushPromises()
      expect(vi.getTimerCount()).toBe(1)
      page.controller.close()
      page.openRow(2)
      race.step('debounce', () => vi.advanceTimersByTime(500))

      await race.releaseInOrder(order)

      expect(finalState(page)).toEqual(ROW_2_DISPLAYED)
      expect(
        mock.history.post.map(({ data }) => JSON.parse(data).metadata)
      ).not.toContainEqual(
        expect.objectContaining({ page_parameter: { id: 99 } })
      )
    }
  )

  test.each(everyOrder(['save', 'row 2 page', 'row 2 data']))(
    'a workflow of a closed page does not close the next one: %s',
    async (_, order) => {
      const page = await mountPage()
      page.openRow(1)
      await race.releaseInOrder(['row 1 page', 'row 1 data'])
      const { session } = displayed()

      // A button of row 1 saves, then closes the modal, then does something else.
      const { $registry, $store, $i18n } = useNuxtApp()
      const after = vi.fn()
      const types = {
        button: { uniqueElementId: () => 'button-20' },
        save: { execute: () => race.hold('save') },
        after: { execute: after },
      }
      const event = new Event({
        app: {
          $store,
          $i18n,
          $registry: {
            get: (registry, type) =>
              types[type] ?? $registry.get(registry, type),
            getAll: (registry) => $registry.getAll(registry),
          },
        },
        name: 'click',
        label: 'Click',
      })
      const fired = event.fire({
        workflowActions: [
          { id: 1, type: 'save', _: {} },
          { id: 2, type: 'close_modal', _: {} },
          { id: 3, type: 'after', _: {} },
        ],
        applicationContext: {
          builder: page.builder,
          page: page.rowPage,
          element: { id: 20, type: 'button' },
          mode: 'public',
          inPageModal: true,
          pageModal: session.controller,
        },
      })
      await flushPromises()

      // The visitor closes row 1 while it saves, and opens row 2.
      page.controller.close()
      page.openRow(2)

      await race.releaseInOrder(order)
      await fired

      expect(finalState(page)).toEqual(ROW_2_DISPLAYED)
      expect(after).not.toHaveBeenCalled()
    }
  )
})
