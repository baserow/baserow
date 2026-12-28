import { vi } from 'vitest'

import FormService from '@baserow/modules/database/services/view/form'

test('encodes the slug and edit token in the form paths', () => {
  const client = { get: vi.fn(), post: vi.fn(), patch: vi.fn() }
  const service = FormService(client)
  const slug = 'a/b?c='
  const editToken = 'd/e?f='

  service.getMetaInformation(slug)
  service.getEditRow(slug, editToken)
  service.submit(slug, {})
  service.uploadFile(new Blob(), undefined, slug)
  service.submitEditRow(slug, editToken, {})

  const form = '/database/views/form/a%2Fb%3Fc%3D'
  const editRow = `${form}/edit-row/d%2Fe%3Ff%3D/`
  const paths = (method) => method.mock.calls.map(([path]) => path)
  expect(paths(client.get)).toEqual([`${form}/submit/`, editRow])
  expect(paths(client.post)).toEqual([
    `${form}/submit/`,
    `${form}/upload-file/`,
  ])
  expect(paths(client.patch)).toEqual([editRow])
})
