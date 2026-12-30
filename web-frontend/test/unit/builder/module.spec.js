import { AUTHOR_CODE_SENTRY_DENY_URLS } from '@baserow/modules/builder/constants'
import builderModule from '@baserow/modules/builder/module'

vi.mock('nuxt/kit', () => ({
  defineNuxtModule: (definition) => definition,
  createResolver: () => ({ resolve: (path) => path }),
  addPlugin: vi.fn(),
  addRouteMiddleware: vi.fn(),
  addTemplate: vi.fn(),
  extendPages: vi.fn(),
}))

const setUpBuilderModule = async () => {
  const hooks = {}
  const nuxt = {
    options: { runtimeConfig: {}, appConfig: {} },
    hook: (name, callback) => {
      ;(hooks[name] ||= []).push(callback)
    },
  }
  await builderModule.setup({}, nuxt)
  const callHook = (name) => (hooks[name] || []).forEach((hook) => hook())
  return { nuxt, callHook }
}

describe('builder module Sentry config', () => {
  test('keeps the author code patterns when a later module replaces the config', async () => {
    const { nuxt, callHook } = await setUpBuilderModule()

    // A module set up after the builder, like SaaS, replaces the config.
    nuxt.options.appConfig.sentry = {
      config: { denyUrls: ['graph.facebook.com'] },
    }
    callHook('modules:done')

    expect(nuxt.options.appConfig.sentry.config.denyUrls).toEqual([
      'graph.facebook.com',
      ...AUTHOR_CODE_SENTRY_DENY_URLS,
    ])
  })

  test('adds the author code patterns when no other module sets a config', async () => {
    const { nuxt, callHook } = await setUpBuilderModule()

    callHook('modules:done')

    expect(nuxt.options.appConfig.sentry.config.denyUrls).toEqual(
      AUTHOR_CODE_SENTRY_DENY_URLS
    )
  })
})
