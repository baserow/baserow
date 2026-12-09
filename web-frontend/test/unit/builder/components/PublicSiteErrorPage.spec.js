import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createI18n } from 'vue-i18n'

import PublicSiteErrorPage from '@baserow/modules/builder/components/PublicSiteErrorPage'
import Button from '@baserow/modules/core/components/Button'

describe('PublicSiteErrorPage', () => {
  // The component calls `useI18n()` in its setup, which needs an i18n instance
  // installed on the app, the plain `mount` doesn't install the Nuxt plugins.
  const createI18nPlugin = () =>
    createI18n({ legacy: false, locale: 'en', messages: { en: {} } })

  const createRouterAndMount = async (pathMatch) => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          name: 'application-builder-page',
          path: '/:pathMatch(.*)*',
          component: { template: '<div />' },
        },
      ],
    })
    await router.push({
      name: 'application-builder-page',
      params: { pathMatch },
    })
    await router.isReady()
    const wrapper = mount(PublicSiteErrorPage, {
      props: {
        error: { statusCode: 404, message: 'Page not found' },
      },
      global: {
        plugins: [router, createI18nPlugin()],
        components: { Button },
        mocks: { $t: (key) => key },
        stubs: { Logo: true },
      },
    })
    return { router, wrapper }
  }

  test('the home action links to the root from an encoded slash path', async () => {
    const { router, wrapper } = await createRouterAndMount('/')

    expect(router.currentRoute.value.fullPath).toBe('/%2F')
    expect(wrapper.find('.placeholder__action a').attributes('href')).toBe('/')
    wrapper.unmount()
  })

  test('the home action reloads when already on the home page', async () => {
    const { router, wrapper } = await createRouterAndMount('')
    const go = vi.spyOn(router, 'go').mockImplementation(() => {})

    await wrapper.find('.placeholder__action a').trigger('click')

    expect(router.currentRoute.value.path).toBe('/')
    expect(go).toHaveBeenCalledWith(0)
    wrapper.unmount()
  })

  const mountWithRouter = (router) =>
    mount(PublicSiteErrorPage, {
      props: {
        error: { statusCode: 404, message: 'Page not found' },
      },
      global: {
        plugins: [router, createI18nPlugin()],
        components: { Button },
        mocks: { $t: (key) => key },
        stubs: { Logo: true },
      },
    })

  test('the home action links to the root of a published application when no route matched', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          name: 'application-builder-page',
          path: '/:pathMatch(.*)*',
          component: { template: '<div />' },
        },
      ],
    })
    // The initial navigation never completed, so the current route has no name.
    expect(router.currentRoute.value.name).toBeUndefined()

    const wrapper = mountWithRouter(router)

    expect(wrapper.find('.placeholder__logo a').attributes('href')).toBe('/')
    expect(wrapper.find('.placeholder__action a').attributes('href')).toBe('/')
    wrapper.unmount()
  })

  test('the home action links to the root of a published application from the health check', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          name: 'builder-health-check',
          path: '/_health',
          component: { template: '<div />' },
        },
        {
          name: 'application-builder-page',
          path: '/:pathMatch(.*)*',
          component: { template: '<div />' },
        },
      ],
    })
    await router.push('/_health')
    await router.isReady()

    const wrapper = mountWithRouter(router)

    expect(wrapper.find('.placeholder__logo a').attributes('href')).toBe('/')
    expect(wrapper.find('.placeholder__action a').attributes('href')).toBe('/')
    wrapper.unmount()
  })

  test('renders without a home action in the preview when no route matched', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          name: 'application-builder-preview',
          path: '/builder/preview/:builderId/:pathMatch(.*)*',
          component: { template: '<div />' },
        },
      ],
    })
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    await router.push('/builder/preview//some-page')
    await router.isReady()
    warn.mockRestore()
    expect(router.currentRoute.value.name).toBeUndefined()

    const wrapper = mountWithRouter(router)

    expect(wrapper.find('.placeholder__title').text()).toBe('Page not found')
    expect(wrapper.find('.placeholder__logo a').exists()).toBe(false)
    expect(wrapper.find('.placeholder__action').exists()).toBe(false)
    wrapper.unmount()
  })

  test('the close tab action replaces home navigation when requested', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          name: 'application-builder-preview',
          path: '/builder/preview/:pathMatch(.*)*',
          component: { template: '<div />' },
        },
      ],
    })
    await router.push({
      name: 'application-builder-preview',
      params: { pathMatch: '' },
    })
    await router.isReady()
    const close = vi.spyOn(window, 'close').mockImplementation(() => {})
    const wrapper = mount(PublicSiteErrorPage, {
      props: {
        error: {
          statusCode: 401,
          message: 'Preview session expired',
          data: { closeTab: true },
        },
      },
      global: {
        plugins: [router, createI18nPlugin()],
        components: { Button },
        mocks: { $t: (key) => key },
        stubs: { Logo: true },
      },
    })

    expect(wrapper.find('.placeholder__action').text()).toBe('action.close')
    expect(wrapper.find('.placeholder__action a').exists()).toBe(false)
    await wrapper.find('.placeholder__action button').trigger('click')
    expect(close).toHaveBeenCalledOnce()
    wrapper.unmount()
    close.mockRestore()
  })
})
