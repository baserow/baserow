import { fileURLToPath } from 'node:url'
import { defineNuxtConfig } from 'nuxt/config'
import baseConfig from './nuxt.config.base.ts'

export default defineNuxtConfig({
  ...baseConfig,
  modules: [...(baseConfig.modules || []), '@nuxt/eslint'],
  devtools: { enabled: true },
  vite: {
    ...baseConfig.vite,
    // Nuxt clears optimizeDeps.include if the client config has an ssr block.
    // Nuxt's build.transpile already covers both chart packages on the server.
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
    // Nuxt's recursive warmup follows dynamic imports, including registry
    // components that the first request may never render.
    warmupEntry: false,
  },
  nitro: {
    ...baseConfig.nitro,
    // A container readiness probe should not compile the Vue application.
    handlers: [
      ...(baseConfig.nitro?.handlers || []),
      {
        route: '/_health',
        handler: fileURLToPath(new URL('./devHealth.ts', import.meta.url)),
      },
    ],
    // Keep locale JSON out of the server entry. Otherwise Rollup generates
    // high resolution source maps for several MB of translations on rebuild.
    inlineDynamicImports: false,
    rollupConfig: {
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
    // Nuxt Kit adds the package root of each local module to build.transpile.
    // For our modules this also matches every dependency in node_modules.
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
