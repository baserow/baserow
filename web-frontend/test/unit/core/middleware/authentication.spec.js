import { describe, test, expect, vi, beforeEach } from 'vitest'
import { mockNuxtImport } from '@nuxt/test-utils/runtime'

import authenticationMiddleware from '@baserow/modules/core/middleware/authentication'
import {
  getTokenIfEnoughTimeLeft,
  setToken,
  setUserSessionCookie,
} from '@baserow/modules/core/utils/auth'

const { store, navigate } = vi.hoisted(() => ({
  store: { current: null },
  navigate: vi.fn(),
}))
mockNuxtImport('navigateTo', () => navigate)
// Nuxt itself also calls useNuxtApp, so only the store is swapped.
mockNuxtImport('useNuxtApp', (original) => () => {
  const nuxtApp = original()
  return store.current ? { ...nuxtApp, $store: store.current } : nuxtApp
})

vi.mock('@baserow/modules/core/utils/auth', async (importOriginal) => ({
  ...(await importOriginal()),
  getTokenIfEnoughTimeLeft: vi.fn(),
  setToken: vi.fn(),
  setUserSessionCookie: vi.fn(),
}))

const encode = (value) =>
  btoa(JSON.stringify(value))
    .replace(/=+$/, '')
    .replace(/\+/g, '-')
    .replace(/\//g, '_')

const buildToken = (claims) =>
  `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode(claims)}.signature`

const buildStore = () => {
  const dispatch = vi.fn().mockResolvedValue()
  store.current = { getters: { 'auth/isAuthenticated': false }, dispatch }
  return { dispatch }
}

describe('authentication middleware', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getTokenIfEnoughTimeLeft.mockResolvedValue(null)
  })

  test('uses the cookie token when the query token is of the same session', async () => {
    const { dispatch } = buildStore()
    const queryToken = buildToken({ jti: 'first' })
    const cookieToken = buildToken({ jti: 'second', session_id: 'first' })
    getTokenIfEnoughTimeLeft.mockResolvedValue(cookieToken)

    await authenticationMiddleware({
      query: { token: queryToken, user_session: 'signed' },
    })

    expect(dispatch).toHaveBeenCalledWith('auth/refresh', cookieToken)
    expect(setToken).not.toHaveBeenCalled()
    expect(setUserSessionCookie).not.toHaveBeenCalled()
  })

  test('uses the query token when it is of another session', async () => {
    const { dispatch } = buildStore()
    const queryToken = buildToken({ jti: 'other' })
    getTokenIfEnoughTimeLeft.mockResolvedValue(
      buildToken({ jti: 'second', session_id: 'first' })
    )

    await authenticationMiddleware({
      query: { token: queryToken, user_session: 'signed' },
    })

    expect(dispatch).toHaveBeenCalledWith('auth/refresh', queryToken)
    expect(setToken).toHaveBeenCalledWith(expect.anything(), queryToken)
    expect(setUserSessionCookie).toHaveBeenCalledWith(
      expect.anything(),
      'signed'
    )
  })

  test('uses the cookie token without a query token', async () => {
    const { dispatch } = buildStore()
    const cookieToken = buildToken({ jti: 'first' })
    getTokenIfEnoughTimeLeft.mockResolvedValue(cookieToken)

    await authenticationMiddleware({ query: {} })

    expect(dispatch).toHaveBeenCalledWith('auth/refresh', cookieToken)
    expect(setToken).not.toHaveBeenCalled()
    expect(setUserSessionCookie).not.toHaveBeenCalled()
  })

  test('opens the original page once the token is stored', async () => {
    buildStore()

    await authenticationMiddleware({
      query: {
        token: buildToken({ jti: 'first' }),
        original: '/database/1/table/2?a=b',
      },
    })

    expect(setToken).toHaveBeenCalled()
    expect(navigate).toHaveBeenCalledWith('/database/1/table/2?a=b', {
      external: true,
    })
  })

  test('opens the original page from a page with strict cookies', async () => {
    buildStore()
    const publicConfig = useRuntimeConfig().public
    const sameSite = publicConfig.baserowFrontendSameSiteCookie
    publicConfig.baserowFrontendSameSiteCookie = 'Strict'

    try {
      await authenticationMiddleware({
        query: {
          token: buildToken({ jti: 'first' }),
          original: '/database/1/table/2',
        },
      })
    } finally {
      publicConfig.baserowFrontendSameSiteCookie = sameSite
    }

    expect(navigate).toHaveBeenCalledWith('/database/1/table/2', {
      external: true,
      redirectCode: 200,
    })
  })

  test.each([
    '//other.example',
    '/\\other.example',
    '/\t/other.example',
    'https://other.example',
    'javascript:alert(1)',
    'relative',
    '',
    ['/a', '/b'],
  ])('does not open %j as the original page', async (original) => {
    buildStore()

    await authenticationMiddleware({
      query: { token: buildToken({ jti: 'first' }), original },
    })

    expect(navigate).not.toHaveBeenCalled()
  })

  test('ignores the original page without a query token', async () => {
    buildStore()
    getTokenIfEnoughTimeLeft.mockResolvedValue(buildToken({ jti: 'first' }))

    await authenticationMiddleware({ query: { original: '/dashboard' } })

    expect(navigate).not.toHaveBeenCalled()
  })
})
