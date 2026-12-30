import {
  defineNuxtModule,
  addPlugin,
  createResolver,
  extendPages,
  addTemplate,
  addRouteMiddleware,
} from 'nuxt/kit'
import { routes } from './routes'
import { AUTHOR_CODE_SENTRY_DENY_URLS } from './constants'
import { locales } from '../../config/locales.js'

export default defineNuxtModule({
  meta: {
    name: '@baserow/builder',
    configKey: 'builder',
  },
  dependsOn: ['core'],
  async setup(options, nuxt) {
    const { resolve } = createResolver(import.meta.url)

    nuxt.options.runtimeConfig.public ||= {}
    nuxt.options.runtimeConfig.public.builderPreviewUrl ??=
      'http://localhost:3000'
    nuxt.options.runtimeConfig.public.builderDangerousRelaxPreviewSecurity ??= false

    // The core Sentry setup reads `appConfig.sentry.config`, so errors thrown by
    // an application's custom JavaScript aren't reported as Baserow errors. The
    // patterns are added once every module is set up, because a module loaded
    // later, like SaaS, may replace that config with its own.
    nuxt.hook('modules:done', () => {
      nuxt.options.appConfig.sentry ||= {}
      nuxt.options.appConfig.sentry.config ||= {}
      nuxt.options.appConfig.sentry.config.denyUrls = [
        ...(nuxt.options.appConfig.sentry.config.denyUrls || []),
        ...AUTHOR_CODE_SENTRY_DENY_URLS,
      ]
    })

    // Add main plugin
    addPlugin(resolve('./plugin.js'))

    // Add global plugin
    addPlugin(resolve('./plugins/global.js'))
    addPlugin(resolve('./plugins/authorCode.js'))
    addPlugin(resolve('./plugins/previewClientHandler.js'))
    addPlugin(resolve('./plugins/publishedSiteClientHandler.js'))
    addPlugin(resolve('./plugins/router.js'))
    addPlugin(resolve('./plugins/realtime.js'))

    addRouteMiddleware({
      name: 'selectWorkspaceBuilderPage',
      path: resolve('./middleware/selectWorkspaceBuilderPage.js'),
    })
    addRouteMiddleware({
      name: 'exchangePreviewToken',
      path: resolve('./middleware/exchangePreviewToken.js'),
    })
    addRouteMiddleware({
      name: 'userSourceAuthProviderCallback',
      path: resolve('./middleware/userSourceAuthProviderCallback.js'),
    })

    // Add routes
    extendPages((pages) => {
      pages.push(...routes)
    })

    // Register i18n translations
    nuxt.hook('i18n:registerModule', (register) => {
      register({
        langDir: resolve('./locales'),
        locales,
      })
    })

    nuxt.hook('vite:extendConfig', (config) => {
      config.server ||= {}
      config.server.allowedHosts = true
    })
  },
})
