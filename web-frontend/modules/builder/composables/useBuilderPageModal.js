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

/**
 * @typedef {Object} BuilderPageModal
 * @property {import('vue').ShallowRef<Object|null>} state The page displayed in the
 *  modal, as `{ key, page, pageParamsValue }`, or `null` when it's closed.
 * @property {(url: string, options?: Object) => Promise<void>} open Displays the
 *  page an internal URL leads to in the modal, in place of the page it displays
 *  already. Resolves once the modal closes.
 * @property {() => void} close Closes the modal.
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
  // Identifies the last call to `open`, so a slow call doesn't replace the page a
  // later one displays.
  let lastOpening = 0
  // Resolves the calls to `open` waiting for the modal they displayed to close.
  let waitingForClose = []

  /**
   * Hides the modal. The calls to `open` waiting for it resolve, so the actions
   * that follow the one that opened it run, unless the visitor is leaving the
   * page: the page they would run on is gone.
   *
   * @param {Boolean} leaving Whether the visitor navigates away.
   */
  const hide = (leaving) => {
    lastOpening += 1
    const waiting = waitingForClose
    waitingForClose = []
    if (state.value) {
      state.value = null
    }
    if (!leaving) {
      waiting.forEach((resolve) => resolve())
    }
  }

  const close = () => hide(false)

  const navigateTo = async (url) => {
    hide(true)
    if (url !== route.fullPath) {
      await router.push(url)
    }
  }

  /**
   * Displays the page an internal URL leads to in the modal. It loads the page's
   * elements, data sources and actions, and sets its parameters from the URL.
   * Navigates instead when the URL doesn't lead to another page that can be
   * displayed, and tells the visitor when they aren't allowed to view it.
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

    const opening = ++lastOpening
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

    await Promise.all([
      store.dispatch('dataSource/fetchPublished', { page: modalPage }),
      store.dispatch('element/fetchPublished', { builder, page: modalPage }),
      store.dispatch('builderWorkflowAction/fetchPublished', {
        page: modalPage,
      }),
    ])

    const pageParamsValue = getPageParamsValue(
      modalPage,
      found.params,
      found.query
    )

    await DataProviderType.initAll($registry.getAll('builderDataProvider'), {
      builder,
      page: modalPage,
      pageParamsValue,
      mode,
    })

    if (opening !== lastOpening) {
      return
    }

    state.value = { key: url, page: modalPage, pageParamsValue }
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
