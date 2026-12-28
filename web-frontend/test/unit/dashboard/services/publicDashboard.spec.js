import { vi } from 'vitest'

import PublicDashboardService from '@baserow/modules/dashboard/services/publicDashboard'

test('encodes the slug in the public dashboard paths', () => {
  const client = { get: vi.fn(), post: vi.fn() }
  const service = PublicDashboardService(client)
  const slug = 'a/b?c='

  service.fetchInfo(slug)
  service.fetchAuthInfo(slug)
  service.dispatch(slug, 1)
  service.auth(slug, 'password')

  const dashboard = '/dashboard/public/a%2Fb%3Fc%3D'
  const paths = (method) => method.mock.calls.map(([path]) => path)
  expect(paths(client.get)).toEqual([`${dashboard}/`, `${dashboard}/auth/`])
  expect(paths(client.post)).toEqual([
    `${dashboard}/data-sources/1/dispatch/`,
    `${dashboard}/auth/`,
  ])
})
