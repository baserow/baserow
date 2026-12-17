import { nextTick } from 'vue'
import { useNuxtApp, useRouter, useRuntimeConfig } from '#imports'

import { carriesPrivateLinkToken } from '@baserow/modules/core/utils/templatePrivateLink'
import { getPageWorkspaceId } from '@baserow/modules/core/utils/workspace'
import {
  getPosthogOptions,
  getPublishedPageViewProperties,
  isPublishedSite,
} from '@baserow/modules/core/utils/publishedSite'

export default defineNuxtPlugin({
  name: 'posthog',
  parallel: true,
  async setup() {
    const router = useRouter()
    const runtimeConfig = useRuntimeConfig()
    const nuxtApp = useNuxtApp()

    const projectApiKey = runtimeConfig.public.posthogProjectApiKey
    const host = runtimeConfig.public.posthogHost

    if (!import.meta.client || (!projectApiKey && !host)) {
      return
    }

    const publishedSite = isPublishedSite(
      window.location.hostname,
      runtimeConfig.public
    )

    const options = getPosthogOptions({
      host,
      publishedSite,
      overrides: runtimeConfig.public.posthogOptions,
    })
    // A sign in with SSO lands on a page with the refresh token and the session
    // in its URL, until the layout removes them.
    const preventsTracking = (route) =>
      !!route.meta.preventPageViewTracking ||
      carriesPrivateLinkToken(route.fullPath) ||
      'token' in route.query ||
      'user_session' in route.query

    const posthog = await import('posthog-js')
      .then((module) => module.default)
      .catch(() => null)
    if (!posthog) {
      return
    }

    // A page that isn't tracked is never recorded either, because a recording
    // holds its URL.
    const recordSessions = !publishedSite && !options.disable_session_recording
    const { pathname, search, hash } = window.location
    let recording =
      recordSessions &&
      !preventsTracking(router.resolve(pathname + search + hash))
    posthog.init(projectApiKey, {
      ...options,
      disable_session_recording: !recording,
    })

    if (publishedSite) {
      // A published application only reports its page views. The rest of the app
      // gets this function instead of `$posthog`, so nothing else can be captured.
      nuxtApp.provide('capturePublishedPageView', (page) => {
        posthog.capture(
          '$pageview',
          getPublishedPageViewProperties(window.location, page)
        )
      })
      return
    }

    nuxtApp.provide('posthog', posthog)

    if (recordSessions) {
      router.beforeEach((to) => {
        if (recording && preventsTracking(to)) {
          recording = false
          posthog.stopSessionRecording()
        }
      })
    }

    router.afterEach((to) => {
      // The current route is checked instead of `to`, which is the page that
      // wasn't reached when the navigation is aborted.
      if (
        recordSessions &&
        !recording &&
        !preventsTracking(router.currentRoute.value)
      ) {
        recording = true
        posthog.startSessionRecording()
      }

      nextTick(() => {
        // The first event of a visit makes its URL the one of the session and
        // of the person, so nothing is sent while the page isn't tracked. The
        // current route can differ from `to` when the URL was changed since.
        if (
          preventsTracking(to) ||
          preventsTracking(router.currentRoute.value)
        ) {
          return
        }

        const isAuthenticated = nuxtApp.$store.getters['auth/isAuthenticated']
        const userId = nuxtApp.$store.getters['auth/getUserId']
        const userEmail = nuxtApp.$store.getters['auth/getUsername']

        if (
          isAuthenticated &&
          userId &&
          userId.toString() !== posthog.get_distinct_id()
        ) {
          posthog.identify(userId, { user_email: userEmail })
        }

        posthog.capture('$pageview', {
          $current_url: `${window.location.origin}${to.fullPath}`,
          workspace_id: getPageWorkspaceId(nuxtApp, to),
        })
      })
    })
  },
})
