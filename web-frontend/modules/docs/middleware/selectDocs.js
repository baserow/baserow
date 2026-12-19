import { StoreItemLookupError } from '@baserow/modules/core/errors'
import { normalizeError } from '@baserow/modules/database/utils/errors'
import { FF_DOCS } from '@baserow/modules/core/plugins/featureFlags'

/**
 * Selects the docs application and workspace of the route params.
 */
export default defineNuxtRouteMiddleware(async (to) => {
  const nuxtApp = useNuxtApp()
  const store = nuxtApp.$store

  if (!nuxtApp.$featureFlagIsEnabled(FF_DOCS)) {
    throw createError({ statusCode: 404, message: 'Page not found.' })
  }

  try {
    const docs = await store.dispatch(
      'application/selectById',
      parseInt(to.params.docsId)
    )
    await store.dispatch('workspace/selectById', docs.workspace.id)
  } catch (e) {
    if (e.response === undefined && !(e instanceof StoreItemLookupError)) {
      throw e
    }
    const statusCode = e.response?.status || 404
    throw createError({
      statusCode,
      message:
        statusCode === 404 ? 'Docs not found.' : normalizeError(e).message,
      data: { report: statusCode !== 404 },
      fatal: true,
    })
  }
})
