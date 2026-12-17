import { prepareDispatchParams } from '@baserow/modules/builder/utils/params'
import { getBuilderPreviewApiPath } from '@baserow/modules/builder/utils/preview'

const getRenderPath = (builderId, previewPath, publicPath) =>
  builderId
    ? getBuilderPreviewApiPath(builderId, previewPath)
    : `builder/domains/published/${publicPath}`

/**
 * The request config that cancels a request when the given signal aborts, or no
 * config without a signal.
 */
const signalConfig = (signal) => (signal ? { signal } : undefined)

const PublishedBuilderService = (client) => {
  return {
    publish(domain) {
      return client.post(`builder/domains/${domain.id}/publish/async/`, {
        domain_id: domain.id,
      })
    },
    fetchByDomain(domain) {
      return client.get(`builder/domains/published/by_name/${domain}/`)
    },
    fetchById(builderId) {
      return client.get(`builder/domains/published/by_id/${builderId}/`)
    },
    fetchPreview(builderId) {
      return client.get(getBuilderPreviewApiPath(builderId, 'current/'))
    },
    createPreviewGrant(builderId, path) {
      // Keep the editor JWT as primary by skipping preview request handling.
      return client.post(
        `builder/preview/${builderId}/grant/`,
        { path },
        { skipBuilderPreviewRequestHandling: true }
      )
    },
    fetchElements(page, builderId = null, signal = null) {
      return client.get(
        getRenderPath(
          builderId,
          `pages/${page.id}/elements/`,
          `page/${page.id}/elements/`
        ),
        signalConfig(signal)
      )
    },
    fetchDataSources(pageId, builderId = null, signal = null) {
      return client.get(
        getRenderPath(
          builderId,
          `pages/${pageId}/data-sources/`,
          `page/${pageId}/data_sources/`
        ),
        signalConfig(signal)
      )
    },
    fetchWorkflowActions(pageId, builderId = null, signal = null) {
      return client.get(
        getRenderPath(
          builderId,
          `pages/${pageId}/workflow-actions/`,
          `page/${pageId}/workflow_actions/`
        ),
        signalConfig(signal)
      )
    },
    dispatch(
      dataSourceId,
      dispatchContext,
      dispatchRefinements,
      signal = null,
      builderId = null
    ) {
      const params = prepareDispatchParams(dispatchRefinements)
      const config = { params }

      if (signal !== null) {
        config.signal = signal
      }

      return client.post(
        getRenderPath(
          builderId,
          `data-sources/${dataSourceId}/dispatch/`,
          `data-source/${dataSourceId}/dispatch/`
        ),
        { metadata: dispatchContext },
        config
      )
    },
    dispatchAll(pageId, params, builderId = null, signal = null) {
      return client.post(
        getRenderPath(
          builderId,
          `pages/${pageId}/dispatch-data-sources/`,
          `page/${pageId}/dispatch-data-sources/`
        ),
        { metadata: params },
        signalConfig(signal)
      )
    },
  }
}

/** Fetches a preview or published Builder using its route identifiers. */
export const fetchPublicBuilder = async (
  client,
  { mode = 'public', builderId = null, domain = null }
) => {
  const service = PublishedBuilderService(client)
  if (mode === 'preview') {
    return (await service.fetchPreview(builderId)).data
  }
  if (builderId !== null) {
    return (await service.fetchById(builderId)).data
  }
  return (await service.fetchByDomain(domain)).data
}

export default PublishedBuilderService
