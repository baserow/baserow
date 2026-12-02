import { TestApp } from '@baserow/test/helpers/testApp'
import {
  getToken,
  setToken,
  unsetToken,
  userSourceCookieTokenName,
} from '@baserow/modules/core/utils/auth'

const encode = (value) =>
  btoa(JSON.stringify(value))
    .replace(/=+$/, '')
    .replace(/\+/g, '-')
    .replace(/\//g, '_')

const token = (payload) =>
  [encode({ alg: 'none' }), encode(payload), ''].join('.')

const accessToken = token({ user_id: 1, email: 'visitor@example.com' })

describe('User source user store', () => {
  let testApp = null
  let store = null
  let application = null

  const login = (refresh) =>
    store.dispatch('userSourceUser/login', {
      application,
      access: accessToken,
      refresh,
    })

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
    application = { id: 1 }
    store.dispatch('userSourceUser/setCurrentApplication', { application })
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    // The cookie of a test must not be the one the next test starts with.
    await unsetToken(testApp.nuxtApp, userSourceCookieTokenName)
    await testApp.afterEach()
  })

  test('forgets the login when another tab logged out', async () => {
    await login(token({ jti: 'login' }))
    await unsetToken(testApp.nuxtApp, userSourceCookieTokenName)

    const forgotten = await store.dispatch(
      'userSourceUser/forgetLoginEndedElsewhere',
      { application }
    )

    expect(forgotten).toBe(true)
    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      false
    )
  })

  test('forgets the login when another tab logged in again', async () => {
    await login(token({ jti: 'login' }))
    await setToken(
      testApp.nuxtApp,
      token({ jti: 'other-login' }),
      userSourceCookieTokenName
    )

    const forgotten = await store.dispatch(
      'userSourceUser/forgetLoginEndedElsewhere',
      { application }
    )

    expect(forgotten).toBe(true)
    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      false
    )
  })

  test('keeps the login while the cookie holds a token of the same session', async () => {
    await login(token({ jti: 'login' }))
    await setToken(
      testApp.nuxtApp,
      token({ jti: 'rotated', session_id: 'login' }),
      userSourceCookieTokenName
    )

    const forgotten = await store.dispatch(
      'userSourceUser/forgetLoginEndedElsewhere',
      { application }
    )

    expect(forgotten).toBe(false)
    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      true
    )
  })

  test('keeps the login when the browser refuses to save the cookie', async () => {
    // The browser of an iframe on another site ignores the cookie writes of the
    // application.
    vi.spyOn(document, 'cookie', 'set').mockImplementation(() => {})

    await login(token({ jti: 'login' }))
    expect(
      await getToken(testApp.nuxtApp, userSourceCookieTokenName)
    ).toBeFalsy()

    const forgotten = await store.dispatch(
      'userSourceUser/forgetLoginEndedElsewhere',
      { application }
    )

    expect(forgotten).toBe(false)
    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      true
    )
  })

  test('keeps a login that was made without a cookie', async () => {
    await store.dispatch('userSourceUser/login', {
      application,
      access: accessToken,
      refresh: token({ jti: 'login' }),
      setCookie: false,
    })

    const forgotten = await store.dispatch(
      'userSourceUser/forgetLoginEndedElsewhere',
      { application }
    )

    expect(forgotten).toBe(false)
    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      true
    )
  })

  test('forgets the login when its refresh token is refused', async () => {
    await login(token({ jti: 'login' }))
    testApp.dontFailOnErrorResponses()
    testApp.mock.onPost('/user-source-auth-refresh/').reply(401, {
      error: 'ERROR_INVALID_REFRESH_TOKEN',
    })

    await expect(
      store.dispatch('userSourceUser/refreshAuth', { application })
    ).rejects.toBeTruthy()

    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      false
    )
  })

  test('keeps the login when refreshing fails for another reason', async () => {
    await login(token({ jti: 'login' }))
    testApp.dontFailOnErrorResponses()
    testApp.mock.onPost('/user-source-auth-refresh/').reply(500)

    await expect(
      store.dispatch('userSourceUser/refreshAuth', { application })
    ).rejects.toBeTruthy()

    expect(store.getters['userSourceUser/isAuthenticated'](application)).toBe(
      true
    )
  })

  test.each([
    [400, 'ERROR_REFRESH_TOKEN_ALREADY_BLACKLISTED', 'fulfilled'],
    [401, 'ERROR_INVALID_REFRESH_TOKEN', 'fulfilled'],
    [400, 'ERROR_REQUEST_BODY_VALIDATION', 'rejected'],
    [500, 'ERROR_UNKNOWN', 'rejected'],
  ])(
    'the log out revoke after a %i %s answer is %s',
    async (status, error, outcome) => {
      await login(token({ jti: 'login' }))
      testApp.dontFailOnErrorResponses()
      testApp.mock
        .onPost('/user-source-token-blacklist/', {
          refresh_token: token({ jti: 'login' }),
        })
        .reply(status, { error })

      const [{ status: settled }] = await Promise.allSettled([
        store.dispatch('userSourceUser/logoff', { application }),
      ])

      expect(settled).toBe(outcome)
    }
  )
})
