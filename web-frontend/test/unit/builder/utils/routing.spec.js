import { createMemoryHistory, createRouter } from 'vue-router'
import resolveElementUrl from '@baserow/modules/builder/utils/urlResolution'

import {
  getPageParamsValue,
  resolvePageFromUrl,
  resolveApplicationRoute,
  resolveBuilderPagePath,
  resolveSafeNextPath,
} from '@baserow/modules/builder/utils/routing'

const createBuilderRouter = () =>
  createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        name: 'application-builder-page',
        path: '/:pathMatch(.*)*',
        component: {},
      },
      {
        name: 'application-builder-preview',
        path: '/builder/preview/:builderId/:pathMatch(.*)*',
        component: {},
      },
    ],
  })

describe('resolveApplicationRoute', () => {
  test.each([
    ['the published homepage', '/'],
    ['the preview homepage', '/builder/preview/263/'],
  ])('resolves %s with an empty catch-all parameter', (_, url) => {
    const homepage = { id: 439, path: '/' }
    const route = createBuilderRouter().resolve(url)

    expect(route.params.pathMatch).toBeFalsy()

    const found = resolveApplicationRoute([homepage], route.params.pathMatch)

    expect(found?.[0]).toBe(homepage)
    expect(found?.[1]).toBe('')
  })
})

describe('resolveBuilderPagePath', () => {
  test.each([
    [undefined, ''],
    [null, ''],
    ['', ''],
    ['products/42', 'products/42'],
    [['products', '42'], 'products/42'],
  ])('normalizes %s', (path, expected) => {
    expect(resolveBuilderPagePath(path)).toBe(expected)
  })
})

describe('resolveSafeNextPath', () => {
  test.each([
    ['/products', '/products'],
    ['%2Fbuilder%2Fpreview%2F2%2Fproducts', '/builder/preview/2/products'],
    ['https%3A%2F%2Fevil.example', null],
    ['%2F%2Fevil.example', null],
    ['%2F%5Cevil.example', null],
    ['%', null],
    [undefined, null],
  ])('resolves %s to %s', (next, expected) => {
    expect(resolveSafeNextPath(next)).toBe(expected)
  })
})

describe('resolvePageFromUrl', () => {
  const rowPage = {
    id: 2,
    path: '/rows/:id',
    path_params: [{ name: 'id', type: 'numeric' }],
    query_params: [{ name: 'tab', type: 'text' }],
  }
  const pages = [
    { id: 1, path: '/', path_params: [], query_params: [] },
    rowPage,
  ]

  test('resolves a published URL with its parameters', () => {
    expect(
      resolvePageFromUrl('/rows/12?tab=a&tag=x&tag=y', pages, 'public', 7)
    ).toEqual({
      page: rowPage,
      params: { id: '12' },
      query: { tab: 'a', tag: ['x', 'y'] },
    })
  })

  test('resolves a preview URL of the same builder', () => {
    expect(
      resolvePageFromUrl('/builder/preview/7/rows/12', pages, 'preview', 7)
    ).toMatchObject({ page: rowPage, params: { id: '12' } })
  })

  test.each([
    ['an external URL', 'https://example.com/rows/12', 'public'],
    ['an unknown page', '/unknown/page', 'public'],
    [
      'a preview URL of another builder',
      '/builder/preview/8/rows/1',
      'preview',
    ],
  ])('resolves nothing for %s', (_, url, mode) => {
    expect(resolvePageFromUrl(url, pages, mode, 7)).toBeNull()
  })
})

describe('getPageParamsValue', () => {
  test('gives an empty value to the query parameters the URL lacks', () => {
    const page = {
      query_params: [
        { name: 'search', type: 'text' },
        { name: 'count', type: 'numeric' },
        { name: 'tab', type: 'text' },
      ],
    }

    expect(getPageParamsValue(page, { id: '3' }, { tab: 'a' })).toEqual({
      id: '3',
      tab: 'a',
      search: '',
      count: null,
    })
  })
})

describe('page parameters of a page opened in a modal', () => {
  const editPage = {
    id: 2,
    shared: false,
    path: '/tasks/:id',
    path_params: [{ name: 'id', type: 'numeric' }],
    query_params: [
      { name: 'from', type: 'text' },
      { name: 'page', type: 'numeric' },
      { name: 'note', type: 'text' },
    ],
  }
  const pages = [
    { id: 1, shared: false, path: '/', path_params: [], query_params: [] },
    editPage,
  ]
  const builder = { id: 7 }
  // The link configuration, with optional query parameters left empty.
  const link = {
    navigation_type: 'page',
    navigate_to_page_id: 2,
    page_parameters: [{ name: 'id', value: '12' }],
    query_parameters: [
      { name: 'from', value: 'table & list' },
      { name: 'page', value: '' },
      { name: 'note', value: '' },
    ],
    target: 'modal',
  }
  const resolveFormula = (value) => value

  test.each(['public', 'preview'])(
    'gets the values configured on the link in %s mode',
    (mode) => {
      const url = resolveElementUrl(link, builder, pages, resolveFormula, mode)
      const { page, params, query } = resolvePageFromUrl(
        url,
        pages,
        mode,
        builder.id
      )

      expect(page).toBe(editPage)
      // The optional query parameters left empty aren't in the URL, and get an
      // empty value for their type.
      expect(getPageParamsValue(page, params, query)).toEqual({
        id: '12',
        from: 'table & list',
        page: null,
        note: '',
      })
    }
  )
})
