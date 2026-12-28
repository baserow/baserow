import { vi } from 'vitest'

import ViewService from '@baserow/modules/database/services/view'
import GridService from '@baserow/modules/database/services/view/grid'

test('encodes the slug of a public view', () => {
  const client = { get: vi.fn() }
  const slug = 'a/b?c='

  ViewService(client).fetchPublicViewInfo(slug)
  ViewService(client).fetchRow(1, 2, slug, true)
  ViewService(client).linkRowFieldLookup(slug, 3, 1)
  GridService(client).fetchPublicFieldAggregations({ slug })

  const encoded = 'a%2Fb%3Fc%3D'
  expect(client.get.mock.calls.map(([path]) => path)).toEqual([
    `/database/views/${encoded}/public/info/`,
    `/database/views/${encoded}/row/2/`,
    `/database/views/${encoded}/link-row-field-lookup/3/`,
    `/database/views/grid/${encoded}/public/aggregations/`,
  ])
})
