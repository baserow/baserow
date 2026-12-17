import { match } from 'path-to-regexp'
import { BUILDER_PREVIEW_PATH_PREFIX } from '@baserow/modules/builder/utils/preview'

export const resolveApplicationRoute = (pages, fullPath) => {
  // Vue Router 5 omits an optional catch-all parameter when it matches the
  // root path. Treat the omitted value as the empty path so the homepage can
  // still be resolved.
  const path = fullPath ?? ''

  for (const page of pages) {
    const matcher = match(page.path.slice(1))
    const matched = matcher(path)

    if (matched) {
      // matched = { path, params, index? }
      return [page, matched.path, matched.params]
    }
  }

  return undefined
}

export const resolveBuilderPagePath = (pathMatch) =>
  Array.isArray(pathMatch) ? pathMatch.join('/') : pathMatch || ''

/** Decodes an internal next destination, rejecting external URLs. */
export const resolveSafeNextPath = (next) => {
  if (typeof next !== 'string') {
    return null
  }

  try {
    const decoded = decodeURIComponent(next)
    const internalOrigin = 'http://builder.internal'
    const resolved = new URL(decoded, internalOrigin)
    if (!decoded.startsWith('/') || resolved.origin !== internalOrigin) {
      return null
    }
    return `${resolved.pathname}${resolved.search}${resolved.hash}`
  } catch {
    return null
  }
}

/**
 * Builds the value of every parameter of a page: the path parameters, the
 * query string values, and an empty value for each query parameter that the
 * query string doesn't have.
 *
 * @param {Object} page The page the parameters belong to.
 * @param {Object} pathParams The path parameters matched in the URL.
 * @param {Object} query The query string values.
 * @returns {Object} The value of each parameter, by name.
 */
export const getPageParamsValue = (page, pathParams, query) => {
  const pageParamsValue = Object.assign({}, query, pathParams)
  page.query_params.forEach((queryParam) => {
    if (queryParam.name in pageParamsValue) {
      return
    }
    pageParamsValue[queryParam.name] = queryParam.type === 'text' ? '' : null
  })
  return pageParamsValue
}

/**
 * Finds the page an internal URL of the application leads to, as
 * `resolveElementUrl` generates it.
 *
 * @param {String} url An internal URL, with the preview prefix in preview mode.
 * @param {Array} pages The pages of the application the URL can lead to.
 * @param {String} mode The editor mode of the application.
 * @param {Number} builderId The ID of the builder application.
 * @returns {Object|null} `{ page, params, query }` with the matched page, its path
 *  parameters and the query string values, or `null` when the URL doesn't lead
 *  to one of the pages.
 */
export const resolvePageFromUrl = (url, pages, mode, builderId) => {
  if (typeof url !== 'string' || !url.startsWith('/')) {
    return null
  }

  let resolved
  try {
    resolved = new URL(url, 'http://builder.internal')
  } catch {
    return null
  }

  let path = resolved.pathname
  if (mode === 'preview') {
    const previewPath = `${BUILDER_PREVIEW_PATH_PREFIX}/${builderId}`
    if (path !== previewPath && !path.startsWith(`${previewPath}/`)) {
      return null
    }
    path = path.slice(previewPath.length)
  }

  const found = resolveApplicationRoute(pages, path.replace(/^\//, ''))
  if (!found) {
    return null
  }

  const query = {}
  for (const name of new Set(resolved.searchParams.keys())) {
    const values = resolved.searchParams.getAll(name)
    query[name] = values.length === 1 ? values[0] : values
  }

  const [page, , params] = found
  return { page, params, query }
}
