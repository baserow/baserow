import {
  defineNuxtModule,
  addPlugin,
  createResolver,
  addRouteMiddleware,
  extendPages,
} from 'nuxt/kit'
import { routes } from './routes'
import { locales } from '../../config/locales.js'

export default defineNuxtModule({
  meta: {
    name: '@baserow/docs',
    configKey: 'docs',
  },
  setup(options, nuxt) {
    const { resolve } = createResolver(import.meta.url)

    addPlugin(resolve('./plugin.js'))

    addRouteMiddleware({
      name: 'selectDocs',
      path: resolve('./middleware/selectDocs.js'),
      global: false,
    })

    extendPages((pages) => {
      pages.push(...routes)
    })

    nuxt.hook('i18n:registerModule', (register) => {
      // Other languages are added through Weblate, until then English is used.
      register({
        langDir: resolve('./locales'),
        locales: locales.filter(({ code }) => code === 'en'),
      })
    })
  },
})
