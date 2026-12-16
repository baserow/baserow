import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

import DefaultErrorPage from '@baserow/modules/core/components/DefaultErrorPage'
import Button from '@baserow/modules/core/components/Button'

describe('DefaultErrorPage', () => {
  const page = { template: '<div />' }

  const mountWithRoutes = async (routes) => {
    const router = createRouter({ history: createMemoryHistory(), routes })
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await router.push('/unknown')
    await router.isReady()
    warn.mockRestore()
    return mount(DefaultErrorPage, {
      props: { error: { statusCode: 404, message: 'Page not found' } },
      global: {
        plugins: [router],
        components: { Button },
        mocks: {
          $t: (key) => key,
          $store: {
            getters: {
              'auth/isAuthenticated': false,
              'auth/isUserSessionExpired': false,
            },
          },
        },
        stubs: { Logo: true },
      },
    })
  }

  test('links to Baserow when its routes exist', async () => {
    const wrapper = await mountWithRoutes([
      { name: 'index', path: '/', component: page },
      { name: 'login', path: '/login', component: page },
      { name: 'all-workspaces', path: '/workspaces', component: page },
    ])

    expect(wrapper.find('.placeholder__logo a').attributes('href')).toBe('/')
    expect(wrapper.find('.placeholder__action a').attributes('href')).toBe(
      '/login'
    )
    wrapper.unmount()
  })

  test('renders without links when the routes of Baserow are missing', async () => {
    const wrapper = await mountWithRoutes([
      {
        name: 'application-builder-preview',
        path: '/builder/preview/:builderId/:pathMatch(.*)*',
        component: page,
      },
    ])

    expect(wrapper.find('.placeholder__title').text()).toBe('Page not found')
    expect(wrapper.find('.placeholder__logo a').exists()).toBe(false)
    expect(wrapper.find('.placeholder__action').exists()).toBe(false)
    wrapper.unmount()
  })
})
