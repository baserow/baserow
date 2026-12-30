import {
  getRefreshTokenSessionId,
  getTokenIfEnoughTimeLeft,
  setToken,
  setUserSessionCookie,
} from '@baserow/modules/core/utils/auth'
import { isLocalPath } from '@baserow/modules/core/utils/url'

/**
 * Opens the page the user wanted to see before the SSO login. It's a new request, so
 * that an error of that page is shown on its own URL.
 */
const openOriginalPage = (original) => {
  const { baserowFrontendSameSiteCookie: sameSite } = useRuntimeConfig().public
  if (sameSite?.toLowerCase() !== 'strict') {
    return navigateTo(original, { external: true })
  }

  // Browsers don't send strict cookies when another site started the redirects. With
  // a 200, the page Nuxt adds to the redirect opens the URL instead, which does send
  // them. That page is only a redirect, so it's not cached or used as the referrer.
  if (import.meta.server) {
    useResponseHeader('Cache-Control').value = 'no-store'
    useResponseHeader('Referrer-Policy').value = 'no-referrer'
  }
  return navigateTo(original, { external: true, redirectCode: 200 })
}

export default defineNuxtRouteMiddleware(async (to) => {
  const nuxtApp = useNuxtApp()
  const store = nuxtApp.$store
  const event = import.meta.server ? useRequestEvent() : null

  // If nuxt generate or already authenticated, pass this middleware
  if ((import.meta.server && !event) || store.getters['auth/isAuthenticated']) {
    return
  }

  // token can be in the query string (SSO) or in the cookies (previous session)
  const cookieToken = await getTokenIfEnoughTimeLeft(nuxtApp)
  let refreshToken = to.query.token
  const sessionId = getRefreshTokenSessionId(refreshToken)
  if (
    sessionId &&
    cookieToken &&
    sessionId === getRefreshTokenSessionId(cookieToken)
  ) {
    // Reloading a page that still has the token in its URL. It has been
    // rotated since, and using it again would sign the session off.
    refreshToken = cookieToken
  } else if (refreshToken) {
    await setToken(nuxtApp, refreshToken)
    if (to.query.user_session) {
      await setUserSessionCookie(nuxtApp, to.query.user_session)
    }
  } else {
    refreshToken = cookieToken
  }

  if (refreshToken) {
    try {
      await store.dispatch('auth/refresh', refreshToken)
      // The SSO login always comes back to the same page, with the page the user
      // wanted to open in `original`.
      const { token, original } = to.query
      if (token && isLocalPath(original)) {
        return nuxtApp.runWithContext(() => openOriginalPage(original))
      }
    } catch (error) {
      if (error.response?.status === 401) {
        return nuxtApp.runWithContext(() =>
          navigateTo({ name: 'login' }, { external: true })
        ) // force browser 302 redirect to get rid of the jwt cookie in the request headers
      }
    }
  }
})
