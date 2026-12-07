import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { useNuxtApp, useRouter, useRuntimeConfig } from '#imports'

import plugin from '@baserow/modules/core/plugins/posthog'
import {
  getPosthogOptions,
  getPublishedPageViewProperties,
} from '@baserow/modules/core/utils/publishedSite'

const { posthog } = vi.hoisted(() => ({
  posthog: { init: vi.fn(), capture: vi.fn(), identify: vi.fn() },
}))

vi.mock('posthog-js', () => ({ default: posthog }))

const HOST = 'https://eu.posthog.com'
const CONFIG_KEYS = [
  'posthogProjectApiKey',
  'posthogHost',
  'publicWebFrontendUrl',
  'builderPreviewUrl',
]

describe('posthog plugin', () => {
  let config, original, provide, routerAfterEach

  beforeEach(() => {
    vi.clearAllMocks()
    config = useRuntimeConfig().public
    original = Object.fromEntries(CONFIG_KEYS.map((key) => [key, config[key]]))
    provide = vi.spyOn(useNuxtApp(), 'provide').mockImplementation(() => {})
    routerAfterEach = vi
      .spyOn(useRouter(), 'afterEach')
      .mockImplementation(() => {})
  })

  afterEach(() => {
    const store = useNuxtApp().$store
    store.commit('workspace/UNSELECT')
    store.commit('workspace/SET_ITEMS', [])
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
    ['the selected workspace on a table', '/database/1/table/2', 7],
    // The overview selects its workspace after the navigation has finished.
    ['the workspace of the route on an overview', '/workspace/9', 9],
    ['no workspace for one the user does not have', '/workspace/8', null],
    ['no workspace on the all workspaces page', '/all-workspaces', null],
    ['no workspace on an admin page', '/admin/settings', null],
    ['no workspace on the API docs', '/api-docs', null],
    [
      'no workspace on the API docs of a database',
      '/api-docs/database/1',
      null,
    ],
  ])('tags a page view with %s', async (_, path, workspaceId) => {
    const store = useNuxtApp().$store
    store.commit('workspace/SET_ITEMS', [{ id: 7 }, { id: 9 }])
    store.commit('workspace/SET_SELECTED', store.getters['workspace/get'](7))

    expect(await capturedPageView(path)).toBe(workspaceId)
  })

  test('tags a page view with no workspace when none is selected', async () => {
    expect(await capturedPageView('/database/1/table/2')).toBe(null)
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
