import { shallowRef, toValue, watch } from 'vue'
import { useStore } from 'vuex'
import { useNuxtApp } from '#app'
import { useRoute, useRouter } from '#imports'
import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import {
  getPageParamsValue,
  resolvePageFromUrl,
} from '@baserow/modules/builder/utils/routing'
import { userCanViewPage } from '@baserow/modules/builder/utils/visibility'
import { isCancelError } from '@baserow/modules/builder/utils/error'

/**
 * @typedef {Object} BuilderPageModal
 * @property {import('vue').ShallowRef<Object|null>} state The page displayed in the
 *  modal, as `{ session, page, pageParamsValue }`, or `null` when it's closed.
 *  `session` is the `BuilderPageModalSession` of the call to `open` that
 *  displayed it.
 * @property {(url: string, options?: Object) => Promise<void>} open Displays the
 *  page an internal URL leads to in the modal, in place of the page it displays
 *  already. Resolves once the modal closes.
 * @property {() => void} close Closes the modal.
 */

/**
 * Everything a call to `open` starts belongs to its session: the requests loading
 * the page, then what the page displayed does, like its data source fetches and
 * workflows. The session ends when the modal closes, when another call to `open`
 * replaces it or when the visitor navigates away. What it started then mustn't
 * act anymore: the requests are cancelled through `signal`, and the work that
 * can't be cancelled checks `active` before writing.
 *
 * @typedef {Object} BuilderPageModalSession
 * @property {Number} id Identifies the session.
 * @property {AbortSignal} signal Aborts when the session ends.
 * @property {Boolean} active Whether the session hasn't ended yet.
 * @property {(callback: Function) => void} onEnd Calls the callback once the
 *  session ends, right away if it has already ended.
 * @property {BuilderPageModalController} controller What the page displayed by
 *  the session uses to reach the modal.
 */

/**
 * The modal, as reached by the page it displays. It does nothing once the session
 * of that page has ended, so that a workflow finishing late doesn't close or
 * replace the page opened after it.
 *
 * @typedef {Object} BuilderPageModalController
 * @property {(url: string, options?: Object) => Promise<void>} open
 * @property {() => void} close
 * @property {Boolean} active Whether the session of the page hasn't ended yet.
 */

/**
 * Manages the modal a published page displays another page of the application
 * in. Only one page is displayed at a time.
 *
 * @param {Object} options
 * @param {Object} options.builder The builder application.
 * @param {import('vue').MaybeRefOrGetter<Object>} options.page The page the modal
 *  is opened from.
 * @param {String} options.mode The editor mode of the application.
 * @returns {BuilderPageModal}
 */
export function useBuilderPageModal({ builder, page, mode }) {
  const store = useStore()
  const route = useRoute()
  const router = useRouter()
  const { $registry, $i18n } = useNuxtApp()

  const state = shallowRef(null)
  // The session of the last call to `open`, while it hasn't ended. There is only
  // one at a time: a call to `open` ends the previous one.
  let currentSession = null
  let lastSessionId = 0
  // Resolves the calls to `open` waiting for the modal they displayed to close.
  let waitingForClose = []

  /**
   * Ends the current session, if any: cancels its requests and runs its `onEnd`
   * callbacks.
   */
  const endCurrentSession = () => {
    const ending = currentSession
    currentSession = null
    ending?.end()
  }

  /**
   * Starts a session, see `BuilderPageModalSession`, and makes it the current one.
   *
   * @returns {BuilderPageModalSession}
   */
  const startSession = () => {
    const abortController = new AbortController()
    let endCallbacks = []
    const session = {
      id: ++lastSessionId,
      signal: abortController.signal,
      get active() {
        return !abortController.signal.aborted
      },
      onEnd(callback) {
        if (session.active) {
          endCallbacks.push(callback)
        } else {
          callback()
        }
      },
      end() {
        if (!session.active) {
          return
        }
        abortController.abort()
        const callbacks = endCallbacks
        endCallbacks = []
        callbacks.forEach((callback) => callback())
      },
      controller: {
        open: async (url, options) => {
          if (session.active) {
            return open(url, options)
          }
        },
        close: () => {
          if (session.active) {
            hide(false)
          }
        },
        get active() {
          return session.active
        },
      },
    }
    currentSession = session
    return session
  }

  /**
   * Hides the modal and ends its session. The calls to `open` waiting for it
   * resolve, so the actions that follow the one that opened it run, unless the
   * visitor is leaving the page: the page they would run on is gone.
   *
   * @param {Boolean} leaving Whether the visitor navigates away.
   */
  const hide = (leaving) => {
    endCurrentSession()
    const waiting = waitingForClose
    waitingForClose = []
    if (state.value) {
      state.value = null
    }
    if (!leaving) {
      waiting.forEach((resolve) => resolve())
    }
  }

  /**
   * Closes the modal, as the visitor does.
   */
  const close = () => hide(false)

  const navigateTo = async (url) => {
    hide(true)
    if (url !== route.fullPath) {
      await router.push(url)
    }
  }

  /**
   * Runs a step of the loading of a session. Returns false when the session ended
   * meanwhile, in which case what the step failed with doesn't matter: the
   * requests it made were cancelled. When it fails otherwise, the modal closes as
   * the page it displayed, if any, belonged to an ended session.
   *
   * @param {BuilderPageModalSession} session The session loading.
   * @param {() => Promise} step The step to run.
   * @returns {Promise<Boolean>} Whether the session can go on.
   */
  const runStep = async (session, step) => {
    try {
      await step()
    } catch (error) {
      if (!session.active || isCancelError(error)) {
        return false
      }
      hide(false)
      throw error
    }
    return session.active
  }

  /**
   * Displays the page an internal URL leads to in the modal. It loads the page's
   * elements, data sources and actions, and sets its parameters from the URL.
   * Navigates instead when the URL doesn't lead to another page that can be
   * displayed, and tells the visitor when they aren't allowed to view it.
   *
   * The loading belongs to a new session, which ends the one of the page displayed
   * or loading until now. Nothing is written once the session ended, so a slow
   * call doesn't act on the page a later one displays.
   *
   * The returned promise resolves once the modal closes, so that what opened it
   * can wait for it. It resolves right away when nothing is displayed.
   *
   * @param {String} url An internal URL, as `resolveElementUrl` generates it.
   * @param {Object} options
   * @param {Function} options.onShown Called once the page is displayed.
   * @returns {Promise<void>}
   */
  const open = async (url, { onShown } = {}) => {
    const found = resolvePageFromUrl(
      url,
      store.getters['page/getVisiblePages'](builder),
      mode,
      builder.id
    )

    // The page the modal is opened from can't be displayed inside too as they
    // would share the same parameters, so it's navigated to instead.
    if (!found || found.page.shared || found.page.id === toValue(page).id) {
      return navigateTo(url)
    }

    const modalPage = store.getters['page/getById'](builder, found.page.id)

    if (
      !userCanViewPage(
        store.getters['userSourceUser/getUser'](builder),
        store.getters['userSourceUser/isAuthenticated'](builder),
        modalPage
      )
    ) {
      store.dispatch('builderToast/info', {
        title: $i18n.t('publicPage.authorizedToastTitle'),
        message: $i18n.t('publicPage.authorizedToastMessage'),
      })
      return
    }

    endCurrentSession()
    const session = startSession()
    const { signal } = session
    // A data source fetch the page asked for, e.g. while the visitor typed, would
    // overwrite the contents of the page opened next.
    session.onEnd(() =>
      store.dispatch(
        'dataSourceContent/cancelDebouncedPageDataSourceContentFetch',
        { page: modalPage }
      )
    )

    const fetched = await runStep(session, () =>
      Promise.all([
        store.dispatch('dataSource/fetchPublished', {
          page: modalPage,
          signal,
        }),
        store.dispatch('element/fetchPublished', {
          builder,
          page: modalPage,
          signal,
        }),
        store.dispatch('builderWorkflowAction/fetchPublished', {
          page: modalPage,
          signal,
        }),
      ])
    )
    if (!fetched) {
      return
    }

    const pageParamsValue = getPageParamsValue(
      modalPage,
      found.params,
      found.query
    )

    // Sets the parameters of the page and fetches its data sources.
    const initialized = await runStep(session, () =>
      DataProviderType.initAll($registry.getAll('builderDataProvider'), {
        builder,
        page: modalPage,
        pageParamsValue,
        mode,
        signal,
      })
    )
    if (!initialized) {
      return
    }

    state.value = { session, page: modalPage, pageParamsValue }
    onShown?.()

    return new Promise((resolve) => {
      waitingForClose.push(resolve)
    })
  }

  // Navigating, e.g. with a link displayed in the modal, closes it.
  watch(
    () => route.path,
    () => hide(true)
  )

  return { state, open, close }
}
