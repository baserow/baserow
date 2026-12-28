import { createMemoryHistory, createRouter } from 'vue-router'

import { routes } from '@baserow_premium/routes'

describe('premium public view routes', () => {
  const component = { template: '<div />' }

  test.each(['kanban', 'calendar', 'timeline'])(
    'the %s route only matches a valid slug',
    (type) => {
      const name = `database-public-${type}-view`
      const { path } = routes.find((route) => route.name === name)
      const router = createRouter({
        history: createMemoryHistory(),
        routes: [
          { name, path, component },
          { name: 'not-found', path: '/:pathMatch(.*)*', component },
        ],
      })
      const resolve = (slug) => router.resolve(`/public/${type}/${slug}`).name

      expect(resolve('AbC_-9')).toBe(name)
      expect(resolve('a%2Fb%3Fc=')).toBe('not-found')
      expect(resolve('a.b')).toBe('not-found')
    }
  )
})
