import { createMemoryHistory, createRouter } from 'vue-router'

import { routes as coreRoutes } from '@baserow/modules/core/routes'
import { routes as dashboardRoutes } from '@baserow/modules/dashboard/routes'
import { routes as databaseRoutes } from '@baserow/modules/database/routes'

const TOKEN = 'a'.repeat(64)

const PUBLIC_ROUTES = [
  ['database-table-form', (slug) => `/form/${slug}`],
  ['database-public-grid-view', (slug) => `/public/grid/${slug}`],
  ['database-public-gallery-view', (slug) => `/public/gallery/${slug}`],
  ['database-public-view-auth', (slug) => `/public/auth/${slug}`],
  ['dashboard-public', (slug) => `/public/dashboard/${slug}`],
  ['dashboard-public-auth', (slug) => `/public/dashboard/${slug}/auth`],
  ['template', (slug) => `/template/${slug}`],
  [
    'template-private-link',
    (slug) => `/template/${slug}/private-link/${TOKEN}`,
  ],
]

describe('public routes with a slug', () => {
  const component = { template: '<div />' }
  const allRoutes = [...coreRoutes, ...dashboardRoutes, ...databaseRoutes]

  test.each(PUBLIC_ROUTES)('%s only matches a valid slug', (name, toPath) => {
    const { path } = allRoutes.find((route) => route.name === name)
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { name, path, component },
        { name: 'not-found', path: '/:pathMatch(.*)*', component },
      ],
    })

    expect(router.resolve(toPath('AbC_-9')).name).toBe(name)
    expect(router.resolve(toPath('a%2Fb%3Fc=')).name).toBe('not-found')
    expect(router.resolve(toPath('a.b')).name).toBe('not-found')
  })
})
