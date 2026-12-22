import { fileURLToPath } from 'node:url'
import { defineNuxtConfig } from 'nuxt/config'
import { devCompiler } from './devCompiler.js'
import { collectGarbageWhenIdle } from './idleGarbageCollection.js'
import baseConfig from './nuxt.config.base.ts'

const lowMemory = process.env.BASEROW_FRONTEND_LOW_MEMORY === 'true'
const sentryEnabled =
  process.env.SENTRY_DSN || process.env.NUXT_PUBLIC_SENTRY_DSN

const modules = (baseConfig.modules || []).filter(
  (mod) => mod !== '@sentry/nuxt/module' || sentryEnabled || !lowMemory
)
if (!lowMemory) {
  modules.push('@nuxt/eslint')
}

const skipDevSourcemaps = {
  name: 'baserow:skip-dev-sourcemaps',
  apply: 'serve',
  enforce: 'pre',
  transform(code) {
    return { code, map: { mappings: '' } }
  },
}

export default defineNuxtConfig({
  ...baseConfig,
  modules,
  // Server rendering compiles and keeps every module a second time.
  ssr: !lowMemory,
  devtools: { enabled: !lowMemory },
  vite: {
    ...baseConfig.vite,
    ...(lowMemory
      ? {
          css: {
            ...baseConfig.vite?.css,
            preprocessorMaxWorkers: 0,
            devSourcemap: false,
          },
          // Nuxt's server stack trace mapper needs source maps, so only skip them on the client.
          $client: {
            vue: { compiler: devCompiler },
            plugins: [skipDevSourcemaps],
          },
        }
      : {}),
    // Nuxt clears optimizeDeps.include if the client config has an ssr block.
    ssr: undefined,
    optimizeDeps: {
      ...baseConfig.vite?.optimizeDeps,
      include: [
        ...(baseConfig.vite?.optimizeDeps?.include || []),
        '@sentry/nuxt',
        '@sentry/replay',
        '@tiptap/extension-code',
        'decamelize',
        'grid-layout-plus',
        'highlight.js/lib/languages/xml',
        'lodash/cloneDeep',
        'lodash/isEqual',
        'lodash/uniqBy',
        'markdown-it/lib/rules_inline/image.mjs',
        'marked',
      ],
    },
    // Nuxt's warmup follows dynamic imports the first request may never render.
    warmupEntry: false,
    server: {
      ...baseConfig.vite?.server,
      ...(lowMemory ? { preTransformRequests: false } : {}),
    },
  },
  nitro: {
    ...baseConfig.nitro,
    ...(lowMemory ? { sourceMap: false } : {}),
    // A container readiness probe should not compile the Vue application.
    handlers: [
      ...(baseConfig.nitro?.handlers || []),
      {
        route: '/_health',
        handler: fileURLToPath(new URL('./devHealth.ts', import.meta.url)),
      },
    ],
    // Otherwise each rebuild maps several MB of locale JSON in the server entry.
    inlineDynamicImports: false,
    rollupConfig: {
      ...(lowMemory ? { cache: false } : {}),
      output: {
        manualChunks(id) {
          if (id.startsWith('\0i18n-json-parse/')) {
            return 'translations'
          }
        },
      },
    },
  },
  hooks: {
    listen() {
      if (lowMemory) {
        collectGarbageWhenIdle()
      }
    },
    // Nuxt Kit adds our root to build.transpile, which matches all node_modules.
    ready(nuxt) {
      nuxt.options.build.transpile = nuxt.options.build.transpile.filter(
        (entry) => entry !== nuxt.options.rootDir
      )
    },
    // Prevent Nitro's devStorage from watching the entire repo root with
    // chokidar, which causes EMFILE on macOS in large monorepos / worktrees.
    // See https://github.com/nuxt/nuxt/issues/30481
    'nitro:config'(nitroConfig) {
      nitroConfig.devStorage ??= {}
      nitroConfig.devStorage['root'] = {
        driver: 'fs-lite',
        readOnly: true,
        base: nitroConfig.rootDir,
      }
    },
  },
})
