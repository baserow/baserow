import _ from 'lodash'
import DataSourceService from '@baserow/modules/builder/services/dataSource'
import PublishedBuilderService from '@baserow/modules/builder/services/publishedBuilder'
import {
  handleDispatchError,
  isCancelError,
} from '@baserow/modules/builder/utils/error'

const state = () => ({})

const fetchTimeoutPerPage = {}

/**
 * "Latest wins" bookkeeping, so that a response answering late doesn't overwrite
 * what a newer request wrote, e.g. when the page modal was opened for another row
 * meanwhile, or when a data source was refreshed during a page fetch.
 *
 * Every request gets an increasing id. A full page fetch is registered for the
 * whole page rather than for the data sources it's expected to return: it answers
 * for every data source of the page, whatever they are when it answers. A fetch by
 * id is registered for its data source only. A response then writes a data source
 * only if no newer request covers it, i.e. its id is at least the latest full fetch
 * of the page and the latest fetch by id of that data source.
 */
let lastRequestId = 0
// Maps a page id to the id of its latest full fetch.
const lastFullFetchPerPage = {}
// Maps `${pageId}:${dataSourceId}` to the id of the latest fetch by id.
const lastFetchByIdPerDataSource = {}
// Maps a page id to the number of its requests in flight, so that it's displayed
// as loading until the last one answers.
const pendingFetchesPerPage = {}

/**
 * Returns true when the request is the latest one covering the data source.
 */
const isLatestFor = (page, dataSourceId, requestId) =>
  requestId >= (lastFullFetchPerPage[page.id] || 0) &&
  requestId >= (lastFetchByIdPerDataSource[`${page.id}:${dataSourceId}`] || 0)

// Maps a held page id to the last fetch asked for while it was held, or `null`.
const heldFetchPerPage = new Map()

const mutations = {
  SET_CONTENT(state, { page, dataSourceId, value }) {
    if (!page.contents) {
      // In Vue 3, direct assignment is reactive
      page.contents = {}
    }

    if (!_.isEqual(page.contents[dataSourceId], value)) {
      // Here we need to change the reference of the dataSourceContents object to
      // trigger computed values that use it in some situation (before the key exists
      // for instance)
      page.contents = {
        ...page.contents,
        [dataSourceId]: value,
      }
    }
  },
  CLEAR_CONTENTS(state, { page }) {
    page.contents = {}
  },
  // Clear only the contents for the specified data source.
  CLEAR_CONTENT(state, { page, dataSourceId }) {
    const contents = Object.assign({}, page.contents)
    delete contents[dataSourceId]
    page.contents = contents
  },
  SET_LOADING(state, { page, value }) {
    page._.dataSourceContentLoading = value
  },
}

/**
 * Counts a request of the page in flight and displays the page as loading.
 */
const startLoading = (commit, page) => {
  pendingFetchesPerPage[page.id] = (pendingFetchesPerPage[page.id] || 0) + 1
  commit('SET_LOADING', { page, value: true })
}

/**
 * Counts a request of the page as done. The page stops loading once none is left.
 */
const endLoading = (commit, page) => {
  pendingFetchesPerPage[page.id] -= 1
  if (pendingFetchesPerPage[page.id] <= 0) {
    delete pendingFetchesPerPage[page.id]
    commit('SET_LOADING', { page, value: false })
  }
}

const actions = {
  /**
   * Fetch the content for every data sources of the given page.
   *
   * Only writes the data sources for which it's still the latest request: a newer
   * fetch of the page, or a newer refresh of one of its data sources, wins (see
   * `isLatestFor`). A request cancelled with the given `signal`, e.g. by closing
   * the page modal that made it, writes nothing and fails silently, like a call
   * superseded for every data source. Both return an empty list of failed data
   * sources.
   *
   * @param {Object} context
   * @param {Object} payload
   * @param {Object} payload.page The page whose data sources are dispatched.
   * @param {Object} payload.data The dispatch context.
   * @param {String} payload.mode The editor mode of the application.
   * @param {AbortSignal} [payload.signal] Cancels the request when it aborts. Only
   *  used in preview and public modes.
   * @returns {Promise<Array>} The data sources that failed, with their error.
   */
  async fetchPageDataSourceContent(
    { commit, rootGetters },
    { page, data: queryData, mode, signal = null }
  ) {
    const { $client } = this
    // Cancelled before it started, e.g. a debounced fetch of a closed page modal:
    // it mustn't count as the latest request of the page.
    if (signal?.aborted) {
      return []
    }
    const requestId = ++lastRequestId
    lastFullFetchPerPage[page.id] = requestId
    startLoading(commit, page)

    let service = DataSourceService
    if (['preview', 'public'].includes(mode)) {
      service = PublishedBuilderService
    }

    const failedDataSources = []
    try {
      const { data } = await service($client).dispatchAll(
        page.id,
        queryData,
        rootGetters['publicBuilder/getPreviewBuilderId'],
        signal
      )

      Object.entries(data).forEach(([dataSourceIdStr, dataContent]) => {
        const dataSourceId = parseInt(dataSourceIdStr, 10)
        if (!isLatestFor(page, dataSourceId, requestId)) {
          return
        }
        if (dataContent._error) {
          failedDataSources.push({
            id: dataSourceId,
            error: { error: dataContent._error, detail: dataContent.detail },
          })
          commit('SET_CONTENT', { page, dataSourceId, value: null })
        } else {
          commit('SET_CONTENT', { page, dataSourceId, value: dataContent })
        }
      })
    } catch (e) {
      if (isCancelError(e) || lastFullFetchPerPage[page.id] !== requestId) {
        return []
      }
      // Keeps the data sources a newer refresh answers for.
      Object.keys(page.contents || {})
        .filter((dataSourceId) => isLatestFor(page, dataSourceId, requestId))
        .forEach((dataSourceId) =>
          commit('CLEAR_CONTENT', { page, dataSourceId })
        )
      throw e
    } finally {
      endLoading(commit, page)
    }
    return failedDataSources
  },

  /**
   * Fetches the content of one data source of the page, as the refresh data source
   * action does. It writes only if no newer request covers the data source (see
   * `isLatestFor`): a late answer, or a late error, is ignored.
   */
  async fetchPageDataSourceContentById(
    { commit, rootGetters },
    { page, dataSourceId, dispatchContext, mode, replace = false }
  ) {
    const { $client } = this
    const requestId = ++lastRequestId
    lastFetchByIdPerDataSource[`${page.id}:${dataSourceId}`] = requestId
    startLoading(commit, page)

    let service = DataSourceService
    if (['preview', 'public'].includes(mode)) {
      service = PublishedBuilderService
    }

    try {
      const { data } = await service($client).dispatch(
        dataSourceId,
        dispatchContext,
        { range: null },
        null,
        rootGetters['publicBuilder/getPreviewBuilderId']
      )

      if (!isLatestFor(page, dataSourceId, requestId)) {
        return
      }

      if (replace) {
        commit('CLEAR_CONTENT', { page, dataSourceId })
      }

      commit('SET_CONTENT', {
        page,
        dataSourceId,
        value: data,
      })
    } catch (error) {
      if (isCancelError(error) || !isLatestFor(page, dataSourceId, requestId)) {
        return
      }
      commit('CLEAR_CONTENT', { page, dataSourceId })
      throw error
    } finally {
      endLoading(commit, page)
    }
  },

  /**
   * Fetches the content of every data source of the page 500ms after the last
   * call for that page, with the data of that call. `signal` is passed to the
   * fetch, see `fetchPageDataSourceContent`.
   */
  debouncedFetchPageDataSourceContent(
    { dispatch },
    { page, data: queryData, mode, signal = null }
  ) {
    if (heldFetchPerPage.has(page.id)) {
      heldFetchPerPage.set(page.id, { page, data: queryData, mode, signal })
      return
    }
    if (fetchTimeoutPerPage[page.id]) {
      clearTimeout(fetchTimeoutPerPage[page.id])
    }
    fetchTimeoutPerPage[page.id] = setTimeout(async () => {
      delete fetchTimeoutPerPage[page.id]
      try {
        await dispatch('fetchPageDataSourceContent', {
          page,
          data: queryData,
          mode,
          signal,
        })
      } catch (error) {
        handleDispatchError(error, this.app)
      }
    }, 500)
  },

  /**
   * Cancels the debounced content fetch of the page that hasn't started yet, e.g.
   * one asked for by a page modal that is closed meanwhile: it would overwrite the
   * contents of the page opened next.
   */
  cancelDebouncedPageDataSourceContentFetch(context, { page }) {
    clearTimeout(fetchTimeoutPerPage[page.id])
    delete fetchTimeoutPerPage[page.id]
  },

  /**
   * Holds the debounced content fetch of the given page. The data source modal
   * holds it while it's open so that a test doesn't dispatch the page's data
   * sources again. The last fetch asked for meanwhile runs on release.
   *
   * The hold is a plain flag per page, not a counter: the first release lifts
   * it whatever the number of holds. That's enough because only one data source
   * modal is open at a time.
   */
  holdPageDataSourceContentFetch(context, { page }) {
    if (!heldFetchPerPage.has(page.id)) {
      heldFetchPerPage.set(page.id, null)
    }
  },

  /**
   * Releases the hold set by `holdPageDataSourceContentFetch`, used by the data
   * source modal so that a test doesn't dispatch the page's data sources again.
   * Runs the last fetch asked for while the page was held, if any.
   */
  releasePageDataSourceContentFetch({ dispatch }, { page }) {
    if (!heldFetchPerPage.has(page.id)) {
      return
    }
    const pending = heldFetchPerPage.get(page.id)
    heldFetchPerPage.delete(page.id)
    if (pending !== null) {
      dispatch('debouncedFetchPageDataSourceContent', pending)
    }
  },

  clearDataSourceContent({ commit }, { page, dataSourceId }) {
    commit('SET_CONTENT', { page, dataSourceId, value: null })
  },

  clearDataSourceContents({ commit }, { page }) {
    commit('CLEAR_CONTENTS', { page })
  },
}

const getters = {
  getDataSourceContents: (state) => (page) => {
    return page.contents || {}
  },
  getLoading: (state) => (page) => {
    return page._.dataSourceContentLoading
  },
}

export default {
  namespaced: true,
  state,
  getters,
  actions,
  mutations,
}
