import { vi } from 'vitest'

import LicenseService from '@baserow_premium/services/license'
import PublicViewExportService from '@baserow_premium/services/publicViewExport'

test('encodes the license id', () => {
  const client = { get: vi.fn() }

  LicenseService(client).fetch('a/b?c=')

  expect(client.get).toHaveBeenCalledWith('/licenses/a%2Fb%3Fc%3D/')
})

test('encodes the slug of a public view export', () => {
  const client = { post: vi.fn() }

  PublicViewExportService(client).export({ slug: 'a/b?c=', values: {} })

  expect(client.post).toHaveBeenCalledWith(
    '/database/view/a%2Fb%3Fc%3D/export-public-view/',
    {},
    {}
  )
})
