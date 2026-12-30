import {
  defineNuxtModule,
  addPlugin,
  extendPages,
  createResolver,
  addRouteMiddleware,
} from '@nuxt/kit'
import { routes } from './routes'
import _ from 'lodash'
import pathe from 'pathe'

import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'

import head from './head'
import {
  patchIconoirStrokeWidth,
  getLocalModuleDirectories,
  findUsedIconoirIcons,
  removeUnusedIconoirIcons,
  splitIconoirCss,
} from './iconoir'

import { locales } from '../../config/locales.js'

const require = createRequire(import.meta.url)

export default defineNuxtModule({
  meta: {
    // Usually the npm package name of your module
    name: '@baserow/core',
    // The key in `nuxt.config` that holds your module options
    configKey: 'core',
  },
  // Default configuration options for your module, can also be a function returning those
  defaults: {},
  // Shorthand sugar to register Nuxt hooks
  hooks: {},
  // The function holding your module logic, it can be asynchronous
  setup(moduleOptions, nuxt) {
    const { resolve } = createResolver(import.meta.url)

    // Nuxt already supplies the charset and a zoomable viewport. Merging meta
    // arrays by index would combine unrelated attributes on the same tag.
    const { meta, ...defaults } = head
    nuxt.options.app.head = _.merge({}, defaults, nuxt.options.app.head)
    nuxt.options.app.head.meta.unshift(...meta)

    // Alias
    nuxt.options.alias['@baserow'] = resolve('../../')

    // Add routes
    extendPages((pages) => {
      pages.push(...routes)
    })

    // Runtime config defaults - values can be overridden at runtime via NUXT_ prefixed env vars
    // See env-remap.mjs for the env var remapping that enables backwards compatibility
    nuxt.options.runtimeConfig.privateBackendUrl = 'http://backend:8000'

    nuxt.options.runtimeConfig.public = _.defaultsDeep(
      nuxt.options.runtimeConfig.public,
      {
        buildDate: new Date().toISOString(),
        gitCommit: process.env.GITHUB_SHA?.slice(0, 7),
        downloadFileViaXhr: '0',
        baserowDisablePublicUrlCheck: false,
        publicBackendUrl: 'http://localhost:8000',
        publicWebFrontendUrl: 'http://localhost:3000',
        initialTableDataLimit: null,
        baserowInvitationBatchLimit: 5,
        hoursUntilTrashPermanentlyDeleted: 24 * 3,
        disableAnonymousPublicViewWsConnections: '',
        baserowMaxImportFileSizeMb: 512,
        featureFlags: '',
        baserowPresenceVisibleUsers: '3',
        baserowDisableGoogleDocsFilePreview: '',
        baserowFrontendSameSiteCookie: 'lax',
        baserowFrontendCookiePrefix: '',
        baserowFrontendJobsPollingTimeoutMs: 2000,
        baserowDashboardDataSourceDispatchConcurrency: 5,
        posthogProjectApiKey: '',
        posthogHost: '',
        posthogOptions: '',
        baserowEmbeddedShareUrl: 'http://localhost:3000',
        baserowUsePgFulltextSearch: 'true',
        integrationLocalBaserowPageSizeLimit: 200,
        automationWorkflowResponseTimeoutMaxSeconds: 20,
        automationWaitMaxSeconds: 21600,
        formulaRangeMaxItems: 10000,
        integrationLocalBaserowBatchOperationSizeLimit: 1000,
        extraPublicWebFrontendHostnames: [],
        baserowBuilderDomains: [],
        baserowRowPageSizeLimit: 200,
        baserowUniqueRowValuesSizeLimit: 100,
        baserowMaxFieldTextLength: 1_000_000,
        baserowDisableSupport: '',
        baserowMcpChatgptPluginUrl: '',
        baserowMcpClaudePluginUrl: '',
        baserowIntegrationsPeriodicMinuteMin: '1',
        mediaUrl: 'http://localhost:4000/media/',
        sentryDsn: '',
        sentryEnvironment: '',
        sentryTracesSampleRate: '0.01',
        sentryReplaysOnErrorSampleRate: '0.1',
      }
    )

    nuxt.hook('i18n:registerModule', (register) => {
      register({
        langDir: resolve('./locales'),
        locales,
      })
    })

    // Load public assets (images and fonts)
    nuxt.hook('nitro:config', async (nitroConfig) => {
      nitroConfig.publicAssets ||= []
      nitroConfig.publicAssets.push({
        baseURL: '/',
        dir: resolve('static'),
      })
    })

    addPlugin(resolve('plugins/store.js'))
    addPlugin(resolve('plugins/filters.js'))
    addPlugin(resolve('plugins/vuexState.js'))
    addPlugin(resolve('plugin.js'))
    addPlugin(resolve('plugins/global.js'))
    addPlugin(resolve('plugins/i18n.js'))
    addPlugin(resolve('plugins/clientHandler.js'))
    addPlugin(resolve('plugins/userSourceClientHandler.js'))
    addPlugin(resolve('plugins/priorityBus.js'))
    addPlugin(resolve('plugins/registry.js'))
    addPlugin(resolve('plugins/permissions.js'))
    addPlugin(resolve('plugins/bus.js'))
    addPlugin(resolve('plugins/realTimeHandler.js'))
    addPlugin(resolve('plugins/chatRuns.js'))
    addPlugin(resolve('plugins/hasFeature.js'))
    addPlugin(resolve('plugins/featureFlags.js'))
    addPlugin(resolve('plugins/papa.js'))
    addPlugin(resolve('plugins/ensureRender.js'))
    addPlugin(resolve('plugins/version.js'))
    addPlugin(resolve('plugins/posthog.js'))
    addPlugin(resolve('plugins/sentry-user.js'))
    addPlugin(resolve('plugins/vueDatepicker.js'))
    addPlugin(resolve('plugins/routeMounted.js'))
    addPlugin(resolve('plugins/storeRegister.js'))
    addPlugin(resolve('plugins/isWebFrontendHostname.js'))

    addRouteMiddleware({
      name: 'authentication',
      path: resolve('./middleware/authentication'),
      global: true, // make sure the middleware is added to every route
    })

    addRouteMiddleware({
      name: 'settings',
      path: resolve('./middleware/settings'),
    })

    addRouteMiddleware({
      name: 'authenticated',
      path: resolve('./middleware/authenticated'),
    })

    addRouteMiddleware({
      name: 'workspacesAndApplications',
      path: resolve('./middleware/workspacesAndApplications'),
    })

    addRouteMiddleware({
      name: 'pendingJobs',
      path: resolve('./middleware/pendingJobs'),
    })

    addRouteMiddleware({
      name: 'staff',
      path: resolve('./middleware/staff'),
    })

    addRouteMiddleware({
      name: 'impersonate',
      path: resolve('./middleware/impersonate'),
    })

    addRouteMiddleware({
      name: 'urlCheck',
      path: resolve('./middleware/urlCheck'),
    })

    addRouteMiddleware({
      name: 'redirectCompletedOnboarding',
      path: resolve('./middleware/redirectCompletedOnboarding'),
    })

    const iconoirCssPath = require.resolve('iconoir/css/iconoir.css')
    // A production build writes a separate file, so that it doesn't replace the
    // full set of a dev server that's running at the same time.
    let patchedIconoirPath = resolve(
      nuxt.options.dev
        ? './assets/scss/vendor/iconoir.scss'
        : './assets/scss/vendor/iconoir.subset.scss'
    )

    let patchedIconoirCss = patchIconoirStrokeWidth(
      readFileSync(iconoirCssPath, 'utf-8')
    )
    // A production build only keeps the icons used in the code of the Baserow
    // modules, including additional modules. The dev server keeps all of them, so
    // that a newly used icon doesn't require a restart.
    if (!nuxt.options.dev) {
      // The previously generated files contain all icon names.
      const usedIcons = findUsedIconoirIcons(
        getLocalModuleDirectories(nuxt.options),
        pathe.dirname(patchedIconoirPath)
      )
      patchedIconoirCss = removeUnusedIconoirIcons(patchedIconoirCss, usedIcons)
    } else if (process.env.BASEROW_FRONTEND_LOW_MEMORY === 'true') {
      // Keep the inline SVGs out of every Sass rebuild without limiting new icons.
      const { scss, css } = splitIconoirCss(patchedIconoirCss)
      const dir = pathe.join(nuxt.options.buildDir, 'iconoir')
      mkdirSync(dir, { recursive: true })
      writeFileSync(pathe.join(dir, 'iconoir.css'), css)
      nuxt.hook('nitro:config', (config) => {
        config.publicAssets.push({ baseURL: '/_iconoir/', dir })
      })
      nuxt.options.app.head.link.push({
        rel: 'stylesheet',
        href: '/_iconoir/iconoir.css',
      })
      patchedIconoirPath = pathe.join(nuxt.options.buildDir, 'iconoir.scss')
      patchedIconoirCss = scss
    }
    mkdirSync(pathe.dirname(patchedIconoirPath), { recursive: true })
    writeFileSync(patchedIconoirPath, patchedIconoirCss, 'utf-8')

    // Alias the npm import to our patched file
    nuxt.options.alias['iconoir/css/iconoir'] = patchedIconoirPath

    // Add the main scss file which contains all the generic scss code.
    nuxt.options.css.push(resolve('./assets/scss/default.scss'))
  },
})
