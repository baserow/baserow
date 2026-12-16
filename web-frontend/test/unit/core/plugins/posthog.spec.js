import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { nextTick } from 'vue'
import { useNuxtApp, useRouter, useRuntimeConfig } from '#imports'

import plugin from '@baserow/modules/core/plugins/posthog'
import {
  getPosthogOptions,
  getPublishedPageViewProperties,
} from '@baserow/modules/core/utils/publishedSite'

const { posthog } = vi.hoisted(() => ({
  posthog: {
    init: vi.fn(),
    capture: vi.fn(),
    identify: vi.fn(),
    get_distinct_id: vi.fn(),
    startSessionRecording: vi.fn(),
    stopSessionRecording: vi.fn(),
  },
}))

vi.mock('posthog-js', () => ({ default: posthog }))

const HOST = 'https://eu.posthog.com'
const CONFIG_KEYS = [
  'posthogProjectApiKey',
  'posthogHost',
  'posthogOptions',
  'publicWebFrontendUrl',
  'builderPreviewUrl',
]

describe('posthog plugin', () => {
  let config, original, provide, routerAfterEach, routerBeforeEach

  beforeEach(() => {
    vi.clearAllMocks()
    config = useRuntimeConfig().public
    original = Object.fromEntries(CONFIG_KEYS.map((key) => [key, config[key]]))
    provide = vi.spyOn(useNuxtApp(), 'provide').mockImplementation(() => {})
    routerAfterEach = vi
      .spyOn(useRouter(), 'afterEach')
      .mockImplementation(() => {})
    routerBeforeEach = vi
      .spyOn(useRouter(), 'beforeEach')
      .mockImplementation(() => {})
  })

  afterEach(() => {
    const store = useNuxtApp().$store
    store.commit('workspace/UNSELECT')
    store.commit('workspace/SET_ITEMS', [])
    store.commit('application/SET_ITEMS', [])
    Object.assign(config, original)
    vi.restoreAllMocks()
  })

  async function capturedPageView(path) {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: window.location.origin,
    })
    await plugin.setup()
    const [trackPageView] = routerAfterEach.mock.calls[0]

    trackPageView(useRouter().resolve(path))
    await nextTick()

    const [event, properties] = posthog.capture.mock.calls.at(-1)
    expect(event).toBe('$pageview')
    expect(properties.$current_url).toBe(`${window.location.origin}${path}`)
    return properties.workspace_id
  }

  test('does nothing when PostHog is not configured', async () => {
    Object.assign(config, { posthogProjectApiKey: '', posthogHost: '' })

    await plugin.setup()

    expect(posthog.init).not.toHaveBeenCalled()
    expect(provide).not.toHaveBeenCalled()
  })

  test('does nothing when the PostHog script cannot be loaded', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
    })
    vi.doMock('posthog-js', () => {
      throw new Error('Blocked by the browser')
    })

    try {
      await plugin.setup()
    } finally {
      vi.doMock('posthog-js', () => ({ default: posthog }))
    }

    expect(posthog.init).not.toHaveBeenCalled()
    expect(provide).not.toHaveBeenCalled()
  })

  test('provides PostHog and tracks the routes on Baserow itself', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: window.location.origin,
    })

    await plugin.setup()

    expect(posthog.init).toHaveBeenCalledWith(
      'phc_test',
      getPosthogOptions({ host: HOST, publishedSite: false })
    )
    expect(provide.mock.calls).toStrictEqual([['posthog', posthog]])
    expect(routerAfterEach).toHaveBeenCalledOnce()
  })

  test.each([
    ['the workspace of the database on a table', '/database/1/table/2', 9],
    [
      'the workspace of the database on a row',
      '/database/1/table/2/3/row/4',
      9,
    ],
    ['the workspace of the builder on a page', '/builder/1/page/2', 9],
    ['the workspace of the automation', '/automation/1/workflow/2', 9],
    ['the workspace of the dashboard', '/dashboard/1', 9],
    ['the workspace of the agent', '/agent/1', 9],
    [
      'no workspace for a database the user does not have',
      '/database/5/table/2',
      null,
    ],
    ['the workspace of the route on an overview', '/workspace/9', 9],
    [
      'the workspace of the route on its settings',
      '/workspace/9/settings/members',
      9,
    ],
    [
      'the workspace of the route on its audit log',
      '/workspace/9/audit-log',
      9,
    ],
    ['no workspace for one the user does not have', '/workspace/8', null],
    ['no workspace on the all workspaces page', '/all-workspaces', null],
    ['no workspace on the recently viewed page', '/recently-viewed', null],
    ['no workspace on an admin page', '/admin/settings', null],
    ['no workspace on the licenses', '/admin/licenses', null],
    ['no workspace on a license', '/admin/license/1', null],
    ['no workspace on the API docs', '/api-docs', null],
    [
      'no workspace on the API docs of a database',
      '/api-docs/database/1',
      null,
    ],
    ['no workspace on a template', '/template/some-template', null],
  ])('tags a page view with %s', async (_, path, workspaceId) => {
    const store = useNuxtApp().$store
    store.commit('workspace/SET_ITEMS', [{ id: 7 }, { id: 9 }])
    store.commit('application/SET_ITEMS', [{ id: 1, workspace: { id: 9 } }])
    // The selected workspace is kept when leaving it, so it never counts.
    store.commit('workspace/SET_SELECTED', store.getters['workspace/get'](7))

    expect(await capturedPageView(path)).toBe(workspaceId)
  })

  describe('with the session recording enabled', () => {
    const UNTRACKED_PAGE = '/reset-password/secret'
    const url = window.location.href
    let router, currentRoute, untrackedPage, otherPage

    beforeEach(() => {
      router = useRouter()
      currentRoute = router.currentRoute.value
    })

    const setup = async () => {
      Object.assign(config, {
        posthogProjectApiKey: 'phc_test',
        posthogHost: HOST,
        posthogOptions: { disable_session_recording: false },
        publicWebFrontendUrl: window.location.origin,
      })
      await plugin.setup()
      untrackedPage = router.resolve(UNTRACKED_PAGE)
      otherPage = router.resolve('/login')
    }

    const navigate = async (to, { aborted = false } = {}) => {
      routerBeforeEach.mock.calls[0][0](to)
      if (!aborted) {
        router.currentRoute.value = to
      }
      routerAfterEach.mock.calls[0][0](to)
      await nextTick()
    }

    afterEach(() => {
      router.currentRoute.value = currentRoute
      window.history.replaceState(null, '', url)
    })

    test('stops the recording on a page that is not tracked', async () => {
      await setup()

      expect(posthog.init.mock.calls[0][1].disable_session_recording).toBe(
        false
      )
      await navigate(otherPage)
      expect(posthog.stopSessionRecording).not.toHaveBeenCalled()
      expect(posthog.startSessionRecording).not.toHaveBeenCalled()

      await navigate(untrackedPage)
      expect(posthog.stopSessionRecording).toHaveBeenCalledOnce()
      expect(posthog.startSessionRecording).not.toHaveBeenCalled()

      await navigate(otherPage, { aborted: true })
      expect(posthog.startSessionRecording).not.toHaveBeenCalled()

      await navigate(otherPage)
      expect(posthog.stopSessionRecording).toHaveBeenCalledOnce()
      expect(posthog.startSessionRecording).toHaveBeenCalledOnce()
    })

    test('resumes the recording when the navigation to the page is aborted', async () => {
      await setup()

      await navigate(untrackedPage, { aborted: true })

      expect(posthog.stopSessionRecording).toHaveBeenCalledOnce()
      expect(posthog.startSessionRecording).toHaveBeenCalledOnce()
    })

    test('starts the recording after the token of a sign in is removed', async () => {
      window.history.replaceState(
        null,
        '',
        '/login?token=secret&user_session=secret'
      )

      await setup()

      expect(posthog.init.mock.calls[0][1].disable_session_recording).toBe(true)
      await navigate(router.resolve('/login?user_session=secret'))
      expect(posthog.startSessionRecording).not.toHaveBeenCalled()

      await navigate(otherPage)
      expect(posthog.startSessionRecording).toHaveBeenCalledOnce()
    })

    test('starts the recording after leaving the page it is opened on', async () => {
      window.history.replaceState(null, '', UNTRACKED_PAGE)

      await setup()

      expect(posthog.init.mock.calls[0][1].disable_session_recording).toBe(true)
      router.currentRoute.value = untrackedPage
      await navigate(untrackedPage)
      expect(posthog.startSessionRecording).not.toHaveBeenCalled()

      await navigate(otherPage)
      expect(posthog.startSessionRecording).toHaveBeenCalledOnce()
    })
  })

  test('sends no page view while the URL carries the token of a sign in', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: window.location.origin,
    })
    await plugin.setup()
    const afterEachHook = routerAfterEach.mock.calls[0][0]

    afterEachHook(
      useRouter().resolve('/login?token=secret&user_session=secret')
    )
    afterEachHook(useRouter().resolve('/login?user_session=secret'))
    await nextTick()
    expect(posthog.capture).not.toHaveBeenCalled()

    afterEachHook(useRouter().resolve('/login'))
    await nextTick()
    expect(posthog.capture.mock.calls).toStrictEqual([
      [
        '$pageview',
        {
          $current_url: `${window.location.origin}/login`,
          workspace_id: null,
        },
      ],
    ])
  })

  test('identifies the user only once the page is tracked', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: window.location.origin,
    })
    const store = useNuxtApp().$store
    const router = useRouter()
    const getters = store.getters
    const currentRoute = router.currentRoute.value
    store.getters = {
      'auth/isAuthenticated': true,
      'auth/getUserId': 1,
      'auth/getUsername': 'user@baserow.io',
    }
    try {
      await plugin.setup()
      const afterEachHook = routerAfterEach.mock.calls[0][0]
      const signIn = router.resolve('/login?token=secret&user_session=secret')
      const page = router.resolve('/login')

      afterEachHook(signIn)
      await nextTick()
      router.currentRoute.value = signIn
      afterEachHook(page)
      await nextTick()
      expect(posthog.identify).not.toHaveBeenCalled()
      expect(posthog.capture).not.toHaveBeenCalled()

      router.currentRoute.value = page
      afterEachHook(page)
      await nextTick()
      expect(posthog.identify.mock.calls).toStrictEqual([
        [1, { user_email: 'user@baserow.io' }],
      ])
      expect(posthog.capture).toHaveBeenCalledOnce()
    } finally {
      store.getters = getters
      router.currentRoute.value = currentRoute
    }
  })

  test('does not touch the recording when it is not enabled', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: window.location.origin,
    })

    await plugin.setup()

    expect(posthog.init.mock.calls[0][1].disable_session_recording).toBe(true)
    expect(routerBeforeEach).not.toHaveBeenCalled()
    routerAfterEach.mock.calls[0][0](useRouter().resolve('/login'))
    await nextTick()
    expect(posthog.startSessionRecording).not.toHaveBeenCalled()
  })

  test('keeps the preview of the editor like Baserow itself', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: 'https://baserow.example',
      builderPreviewUrl: window.location.origin,
    })

    await plugin.setup()

    expect(provide.mock.calls).toStrictEqual([['posthog', posthog]])
  })

  test('only provides the page view capture on a published site', async () => {
    Object.assign(config, {
      posthogProjectApiKey: 'phc_test',
      posthogHost: HOST,
      publicWebFrontendUrl: 'https://baserow.example',
      builderPreviewUrl: 'https://preview.baserow.example',
    })

    await plugin.setup()

    expect(posthog.init).toHaveBeenCalledWith(
      'phc_test',
      getPosthogOptions({ host: HOST, publishedSite: true })
    )
    expect(routerAfterEach).not.toHaveBeenCalled()
    expect(provide).toHaveBeenCalledOnce()
    const [name, capturePublishedPageView] = provide.mock.calls[0]
    expect(name).toBe('capturePublishedPageView')

    const page = { id: 1, path: '/event/:id' }
    capturePublishedPageView(page)

    expect(posthog.capture.mock.calls).toStrictEqual([
      ['$pageview', getPublishedPageViewProperties(window.location, page)],
    ])
    expect(posthog.identify).not.toHaveBeenCalled()
  })
})
