import { TestApp } from '@baserow/test/helpers/testApp'
import {
  getToken,
  setToken,
  userSessionCookieName,
} from '@baserow/modules/core/utils/auth'

const encode = (value) =>
  btoa(JSON.stringify(value))
    .replace(/=+$/, '')
    .replace(/\+/g, '-')
    .replace(/\//g, '_')

describe('Auth store', () => {
  let testApp = null
  let store = null
  let fakeUserData = null

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
    fakeUserData = {
      user: {
        id: 256,
      },
      access_token:
        `eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJ1c2VybmFtZSI6ImpvaG5AZXhhb` +
        `XBsZS5jb20iLCJpYXQiOjE2NjAyOTEwODYsImV4cCI6MTY2MDI5NDY4NiwianRpIjo` +
        `iNDZmNzUwZWUtMTJhMS00N2UzLWJiNzQtMDIwYWM4Njg3YWMzIiwidXNlcl9pZCI6M` +
        `iwidXNlcl9wcm9maWxlX2lkIjpbMl0sIm9yaWdfaWF0IjoxNjYwMjkxMDg2fQ.RQ-M` +
        `NQdDR9zTi8CbbQkRrwNsyDa5CldQI83Uid1l9So`,
    }
    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    testApp.afterEach()
  })

  test('updating user preferences is optimistic and keeps the local value', async () => {
    store.dispatch('auth/forceUpdateUserData', {
      user: { preferences: { sort: 'created', mode: 'expanded' } },
    })
    testApp.mock
      .onPatch('/user/preferences/', { sort: 'name_asc' })
      .reply(200, { sort: 'name_asc', mode: 'expanded' })

    const promise = store.dispatch('auth/updateUserPreferences', {
      sort: 'name_asc',
    })
    expect(store.getters['auth/getUserPreference']('sort')).toBe('name_asc')
    await promise
    expect(store.getters['auth/getUserPreferences']).toStrictEqual({
      sort: 'name_asc',
      mode: 'expanded',
    })
  })

  test('updating user preferences rolls back when the request fails', async () => {
    store.dispatch('auth/forceUpdateUserData', {
      user: { preferences: { sort: 'created' } },
    })
    testApp.mock.onPatch('/user/preferences/').reply(400, {
      error: 'ERROR_REQUEST_BODY_VALIDATION',
    })

    await expect(
      store.dispatch('auth/updateUserPreferences', { sort: 'bogus' })
    ).rejects.toBeTruthy()
    expect(store.getters['auth/getUserPreference']('sort')).toBe('created')
  })

  test('a failed write does not undo a newer change of the same key', async () => {
    store.dispatch('auth/forceUpdateUserData', {
      user: { preferences: { sort: 'created' } },
    })
    testApp.mock.onPatch('/user/preferences/').reply((config) => {
      const values = JSON.parse(config.data)
      return values.sort === 'name_asc' ? [500, {}] : [200, values]
    })

    const failing = store.dispatch('auth/updateUserPreferences', {
      sort: 'name_asc',
    })
    const newer = store.dispatch('auth/updateUserPreferences', {
      sort: 'name_desc',
    })
    await expect(failing).rejects.toBeTruthy()
    await newer
    expect(store.getters['auth/getUserPreference']('sort')).toBe('name_desc')
  })

  test('a token refresh during a write does not undo it', async () => {
    const oldUser = { id: 256, preferences: { sort: 'created' } }
    store.dispatch('auth/forceSetUserData', { ...fakeUserData, user: oldUser })
    testApp.mock.onPatch('/user/preferences/').reply(async (config) => {
      // The client refreshes the access token before a request once it nears
      // expiry; that response carries the user as the backend still knows it.
      await store.dispatch('auth/forceSetUserData', {
        ...fakeUserData,
        user: { id: 256, preferences: { sort: 'created' } },
      })
      return [200, JSON.parse(config.data)]
    })

    await store.dispatch('auth/updateUserPreferences', { sort: 'name_asc' })
    expect(store.getters['auth/getUserPreference']('sort')).toBe('name_asc')
  })

  test('a preference response for a previous user does not touch the next', async () => {
    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
      user: { id: 256, preferences: { sort: 'created' } },
    })
    let resolveResponse
    let requestSent
    const sent = new Promise((resolve) => (requestSent = resolve))
    testApp.mock.onPatch('/user/preferences/').reply(() => {
      requestSent()
      return new Promise((resolve) => (resolveResponse = resolve))
    })

    const promise = store.dispatch('auth/updateUserPreferences', {
      sort: 'name_asc',
    })
    await sent
    // Another account signs in while the request of the first is still out.
    await store.dispatch('auth/forceLogoff')
    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
      user: { id: 257, preferences: { sort: 'name_desc' } },
    })
    resolveResponse([200, { sort: 'name_asc' }])
    await promise

    expect(store.getters['auth/getUserId']).toBe(257)
    expect(store.getters['auth/getUserPreference']('sort')).toBe('name_desc')
  })

  test('a preference response after a logout is ignored', async () => {
    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
      user: { id: 256, preferences: { sort: 'created' } },
    })
    testApp.mock.onPatch('/user/preferences/').reply(200, { sort: 'name_asc' })

    const promise = store.dispatch('auth/updateUserPreferences', {
      sort: 'name_asc',
    })
    await store.dispatch('auth/forceLogoff')
    await promise
    expect(store.getters['auth/isAuthenticated']).toBe(false)
  })

  test('can update a users additional data', () => {
    store.dispatch('auth/forceUpdateUserData', {
      active_licenses: {
        per_workspace: { workspaceId: { test: true } },
      },
    })
    const additionalData = store.getters['auth/getAdditionalUserData']
    expect(JSON.parse(JSON.stringify(additionalData))).toStrictEqual({
      active_licenses: {
        per_workspace: { workspaceId: { test: true } },
      },
    })
  })

  test('updating a users additional data merges with existing values', () => {
    store.dispatch('auth/forceUpdateUserData', {
      active_licenses: {
        per_workspace: { workspaceId: { test: true } },
      },
    })
    store.dispatch('auth/forceUpdateUserData', {
      active_licenses: {
        per_workspace: { workspaceId: { otherKey: true } },
      },
    })
    const additionalData = store.getters['auth/getAdditionalUserData']
    expect(JSON.parse(JSON.stringify(additionalData))).toStrictEqual({
      active_licenses: {
        per_workspace: { workspaceId: { test: true, otherKey: true } },
      },
    })
  })

  test('updating a users additional data overrides arrays', () => {
    store.dispatch('auth/forceUpdateUserData', {
      array_data: [1, 2, 3],
    })
    store.dispatch('auth/forceUpdateUserData', {
      array_data: [3, 4, 5],
    })
    const additionalData = store.getters['auth/getAdditionalUserData']
    expect(JSON.parse(JSON.stringify(additionalData))).toStrictEqual({
      array_data: [3, 4, 5],
    })
  })
  test('updating a users additional data can set to false', () => {
    store.dispatch('auth/forceUpdateUserData', {
      active_licenses: { instance_wide: { premium: true } },
    })
    store.dispatch('auth/forceUpdateUserData', {
      active_licenses: {
        instance_wide: { premium: false },
      },
    })
    const additionalData = store.getters['auth/getAdditionalUserData']
    expect(JSON.parse(JSON.stringify(additionalData))).toStrictEqual({
      active_licenses: {
        instance_wide: { premium: false },
      },
    })
  })

  test('refresh uses the refresh token another tab rotated into the cookie', async () => {
    const refreshToken = (jti) =>
      [encode({ alg: 'none' }), encode({ user_id: 256, jti }), ''].join('.')

    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
      refresh_token: refreshToken('this-tab'),
    })
    await setToken(testApp.nuxtApp, refreshToken('other-tab'))
    testApp.mock
      .onPost('/user/token-refresh/', {
        refresh_token: refreshToken('other-tab'),
      })
      .reply(200, {
        ...fakeUserData,
        refresh_token: refreshToken('rotated'),
        user_session: 'signed-session',
      })

    await store.dispatch('auth/refresh')

    expect(store.getters['auth/refreshToken']).toBe(refreshToken('rotated'))
    expect(await getToken(testApp.nuxtApp)).toBe(refreshToken('rotated'))
    expect(await getToken(testApp.nuxtApp, userSessionCookieName)).toBe(
      'signed-session'
    )
  })

  test('refresh ignores a cookie of another user', async () => {
    const refreshToken = (userId) =>
      [encode({ alg: 'none' }), encode({ user_id: userId }), ''].join('.')

    store.dispatch('auth/forceSetUserData', {
      ...fakeUserData,
      refresh_token: refreshToken(256),
    })
    await setToken(testApp.nuxtApp, refreshToken(999))
    testApp.mock
      .onPost('/user/token-refresh/', { refresh_token: refreshToken(256) })
      .reply(200, { ...fakeUserData, refresh_token: refreshToken(256) })

    await store.dispatch('auth/refresh')

    expect(testApp.mock.history.post[0].data).toBe(
      JSON.stringify({ refresh_token: refreshToken(256) })
    )
  })

  test.each([
    [400, 'ERROR_REFRESH_TOKEN_ALREADY_BLACKLISTED', 'fulfilled'],
    [401, 'ERROR_INVALID_REFRESH_TOKEN', 'fulfilled'],
    [500, 'ERROR_UNKNOWN', 'rejected'],
  ])(
    'the log out revoke after a %i %s answer is %s',
    async (status, error, outcome) => {
      const refreshToken = [encode({ alg: 'none' }), encode({}), ''].join('.')
      store.dispatch('auth/forceSetUserData', {
        ...fakeUserData,
        refresh_token: refreshToken,
      })
      testApp.mock.onPost('/user/token-blacklist/').reply(status, { error })
      const timeouts = vi.spyOn(globalThis, 'setTimeout').mockReturnValue(0)

      await store.dispatch('auth/logoff', { invalidateToken: true })
      const revoke = timeouts.mock.lastCall[0]
      const [{ status: settled }] = await Promise.allSettled([revoke()])

      expect(testApp.mock.history.post[0].data).toBe(
        JSON.stringify({ refresh_token: refreshToken })
      )
      expect(settled).toBe(outcome)
    }
  )

  test('clears the finished install and download toasts on logout, and keeps the other toasts', async () => {
    // The install and the download finished and their result toasts are still
    // shown when the user logs out. The next user must not see them.
    await store.dispatch('toast/add', {
      type: 'installTemplate',
      data: { jobId: 10, template_name: 'Project Tracker', state: 'finished' },
    })
    await store.dispatch('toast/add', {
      type: 'downloadTemplate',
      data: { jobId: 11, template_name: 'Project Tracker', state: 'finished' },
    })
    await store.dispatch('toast/info', { title: 'Logged out', message: '' })

    await store.dispatch('auth/clearAllStoreUserData')

    expect(store.state.toast.items.map((toast) => toast.type)).toEqual([
      'info-neutral',
    ])
  })

  test('ignores the result of an install that arrives after logout', async () => {
    const job = {
      id: 10,
      type: 'install_template',
      state: 'started',
      progress_percentage: 64,
      workspace: { id: 1 },
      template: { id: 5, name: 'Project Tracker' },
      installed_applications: [],
      human_readable_error: '',
    }
    await store.dispatch('toast/add', {
      type: 'installTemplate',
      data: { jobId: 10, template_name: 'Project Tracker' },
    })
    await store.dispatch('job/forceCreate', { ...job })
    // The job status is requested before the user logs out, and the response
    // arrives after.
    let respond
    const responded = new Promise((resolve) => {
      respond = resolve
    })
    testApp.mock.onGet('/jobs/').reply(async () => {
      await responded
      return [
        200,
        {
          jobs: [
            {
              ...job,
              state: 'finished',
              progress_percentage: 100,
              installed_applications: [
                {
                  id: 1,
                  name: 'Projects',
                  order: 1,
                  type: 'database',
                  workspace: { id: 1 },
                  tables: [],
                },
              ],
            },
          ],
        },
      ]
    })
    const polling = store.dispatch('job/updateAll', [10])

    await store.dispatch('auth/clearAllStoreUserData')
    respond()
    await polling

    expect(store.state.toast.items).toEqual([])
    expect(store.getters['application/get'](1)).toBeUndefined()
  })
})
