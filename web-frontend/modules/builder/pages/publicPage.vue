<template>
  <PublicPageContent
    v-if="!pending && !error && asyncDataResult"
    :workspace="workspace"
    :builder="builder"
    :page="currentPage"
    :params="params"
    :path="path"
    :mode="pageMode"
  />
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { useStore } from 'vuex'
import {
  useAsyncData,
  useNuxtApp,
  navigateTo,
  reloadNuxtApp,
  createError,
} from '#app'
import {
  resolveApplicationRoute,
  resolveBuilderPagePath,
  resolveSafeNextPath,
} from '@baserow/modules/builder/utils/routing'

import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import _ from 'lodash'

import {
  getTokenIfEnoughTimeLeft,
  userSourceCookieTokenName,
} from '@baserow/modules/core/utils/auth'
import { useHead, useRequestURL, useRoute, useRuntimeConfig } from '#imports'
import PublicPageContent from '../components/PublicPageContent.vue'
import { prefixInternalResolvedUrl } from '@baserow/modules/builder/utils/urlResolution'
import {
  getBuilderPreviewCookiePath,
  getBuilderPreviewUserSourceAuthConfig,
  getBuilderPreviewUserSourceCookieName,
} from '@baserow/modules/builder/utils/preview'

const logOffAndReturnToLogin = async ({ builder, mode, store, isHomePage }) => {
  await store.dispatch('userSourceUser/logoff', {
    application: builder,
  })
  // Redirect to home page after logout
  const homePath = prefixInternalResolvedUrl('/', 'page', mode, builder.id)
  if (import.meta.client && isHomePage) {
    return reloadNuxtApp({ path: homePath, force: true })
  }
  return navigateTo(homePath)
}

defineOptions({
  name: 'PublicPage',
})

const props = defineProps({
  builderId: {
    type: Number,
    required: false,
    default: null,
  },
  pathMatch: {
    type: String,
    required: false,
    default: null,
  },
  mode: {
    type: String,
    required: false,
    default: 'public',
  },
})

const store = useStore()
const route = useRoute()
const nuxtApp = useNuxtApp()
const config = useRuntimeConfig()

const { $registry, $i18n } = nuxtApp

const requestUrl = useRequestURL()
const requestHostname = requestUrl.hostname
const routeBuilderId =
  props.builderId !== null
    ? Number(props.builderId)
    : route.params.builderId
      ? Number(route.params.builderId)
      : null
const routeMode =
  typeof route.meta.builderPageMode === 'string'
    ? route.meta.builderPageMode
    : null
const mode = routeMode || props.mode
const routePathMatch = resolveBuilderPagePath(
  props.pathMatch !== null ? props.pathMatch : route.params.pathMatch
)

if (mode === 'preview') {
  useHead({
    titleTemplate: '',
    title: '',
  })
}

const {
  data: asyncDataResult,
  error,
  pending,
} = await useAsyncData(
  `publicPage_${requestHostname}_${route.fullPath}`,
  async () => {
    store.dispatch('publicBuilder/setPageMode', mode)
    store.dispatch('userSourceUser/setCurrentApplication', {
      application: null,
    })

    const query = route.query

    const builderId = routeBuilderId

    let builder = store.getters['application/getSelected']
    let needPostBuilderLoading = false

    if (!builder || (builderId && builderId !== builder.id)) {
      try {
        const { id: receivedBuilderId } = await store.dispatch(
          'publicBuilder/fetch',
          { mode, builderId, domain: requestHostname }
        )
        builder = await store.dispatch(
          'application/selectById',
          receivedBuilderId
        )
      } catch (e) {
        if (
          e.response?.data?.error === 'ERROR_BUILDER_PREVIEW_SESSION_INVALID' ||
          e.data?.error === 'ERROR_BUILDER_PREVIEW_SESSION_INVALID'
        ) {
          throw e
        }
        throw createError({
          statusCode: 404,
          message: $i18n.t('publicPage.siteNotFound'),
          data: {
            report: false,
          },
          fatal: true,
        })
      }

      needPostBuilderLoading = true
    }

    store.dispatch('userSourceUser/setCurrentApplication', {
      application: builder,
      userSourceAuthConfig:
        mode === 'preview'
          ? getBuilderPreviewUserSourceAuthConfig(
              builder,
              config.public.builderPreviewUrl
            )
          : null,
    })

    // The login may have ended in another tab since this one loaded a page. It's
    // then forgotten, and a login in the cookie is restored below.
    await store.dispatch('userSourceUser/forgetLoginEndedElsewhere', {
      application: builder,
    })

    let restoredAuthentication = false
    if (
      (!import.meta.server || import.meta.server) &&
      !store.getters['userSourceUser/isAuthenticated'](builder)
    ) {
      const previewUserSourceCookie = mode === 'preview'
      const refreshToken = await getTokenIfEnoughTimeLeft(
        nuxtApp,
        previewUserSourceCookie
          ? getBuilderPreviewUserSourceCookieName()
          : userSourceCookieTokenName,
        previewUserSourceCookie
          ? { path: getBuilderPreviewCookiePath(builder.id) }
          : {}
      )

      if (refreshToken) {
        try {
          await store.dispatch('userSourceUser/refreshAuth', {
            application: builder,
            token: refreshToken,
          })
          restoredAuthentication = true
        } catch (error) {
          if (error.response?.status === 401) {
            // We logoff as the token has probably expired or became invalid
            return logOffAndReturnToLogin({
              builder,
              mode,
              store,
              isHomePage: routePathMatch === '',
            })
          } else {
            throw error
          }
        }
      }
    }

    const nextPath = restoredAuthentication
      ? resolveSafeNextPath(query.next)
      : null
    if (nextPath) {
      return nuxtApp.runWithContext(() =>
        navigateTo(nextPath, { redirectCode: 303 })
      )
    }

    if (needPostBuilderLoading) {
      // Post builder loading task executed once per application
      // It's executed here to make sure we are authenticated at that point
      const sharedPage = await store.getters['page/getSharedPage'](builder)
      await Promise.all([
        store.dispatch('dataSource/fetchPublished', {
          page: sharedPage,
        }),
        store.dispatch('element/fetchPublished', {
          builder,
          page: sharedPage,
        }),
        store.dispatch('builderWorkflowAction/fetchPublished', {
          page: sharedPage,
        }),
      ])

      await DataProviderType.initOnceAll(
        $registry.getAll('builderDataProvider'),
        {
          builder,
          mode,
        }
      )
    }

    // An SSO login error (e.g. the application user limit being reached) is reported
    // back through a query parameter. It is intentionally not handled here so it
    // doesn't take over the whole page with a fatal error: the auth form element
    // renders it inline when the landing page has one, mirroring the email/password
    // login flow, and `PublicPageContent` falls back to a toast for the flows that
    // land on a page without an auth form, like an IdP deep link.

    const found = resolveApplicationRoute(
      store.getters['page/getVisiblePages'](builder),
      routePathMatch
    )

    // Handle 404
    if (!found) {
      throw createError({
        statusCode: 404,
        message: $i18n.t('publicPage.pageNotFound'),
        data: {
          report: false,
        },
        fatal: true,
      })
    }

    const [pageFound, path, pageParams] = found
    // Handle 404
    if (pageFound.shared) {
      throw createError({
        statusCode: 404,
        message: $i18n.t('publicPage.pageNotFound'),
        data: {
          report: false,
        },
        fatal: true,
      })
    }

    // Merge the query string values with the page parameters
    const pageParamsValue = Object.assign({}, query, pageParams)
    pageFound.query_params.forEach((queryParam) => {
      if (queryParam.name in pageParamsValue) {
        return
      }
      if (queryParam.type === 'text') {
        pageParamsValue[queryParam.name] = ''
      } else {
        pageParamsValue[queryParam.name] = null
      }
    })
    const page = await store.getters['page/getById'](builder, pageFound.id)

    try {
      await Promise.all([
        store.dispatch('dataSource/fetchPublished', {
          page,
        }),
        store.dispatch('element/fetchPublished', {
          builder,
          page,
        }),
        store.dispatch('builderWorkflowAction/fetchPublished', {
          page,
        }),
      ])
    } catch (error) {
      if (error.response?.status === 401) {
        // this case can happen if the site has been published with changes in the
        // user source. In this case we want to unlog the user.
        return logOffAndReturnToLogin({
          builder,
          mode,
          store,
          isHomePage: routePathMatch === '',
        })
      } else if (
        error.response?.status === 404 &&
        error.response?.data?.error === 'ERROR_PAGE_DOES_NOT_EXIST'
      ) {
        // The page id isn't valid anymore because the site was published again.
        // In the browser the stale published site interceptor normally reloads the
        // page before we get here, so this only runs during the server render or
        // when that reload was skipped to avoid a reload loop.
        throw createError({
          statusCode: 404,
          statusMessage: $i18n.t('publicPage.pageNotFound'),
          data: {
            report: false,
          },
          fatal: true,
        })
      } else {
        throw error
      }
    }

    await DataProviderType.initAll($registry.getAll('builderDataProvider'), {
      builder,
      page,
      pageParamsValue,
      mode,
    })

    // And finally select the page to display it
    // It is useful for realtime events.
    await store.dispatch('page/selectById', {
      builder,
      pageId: pageFound.id,
    })

    if (!store.getters['auth/isAuthenticated']) {
      // It means that we are visiting a published website
      // We need to populate additional data for the user for license check later
      store.dispatch('auth/forceSetAdditionalData', {
        active_licenses: {
          per_workspace: {
            [builder.workspace.id]: Object.fromEntries(
              (builder.workspace.licenses || []).map((license) => [
                license,
                true,
              ])
            ),
          },
        },
      })
    }

    return {
      workspace: builder.workspace,
      builder,
      currentPage: page,
      params: pageParams,
      path,
      mode,
    }
  }
)

if (error.value) {
  throw error.value
}

if (import.meta.server && asyncDataResult.value?.currentPage) {
  await nuxtApp.callHook('builder:render', {
    builder: asyncDataResult.value.builder,
    mode: asyncDataResult.value.mode,
    requestUrl,
  })
}

const workspace = computed(() => asyncDataResult.value?.workspace)
const builder = computed(() => asyncDataResult.value?.builder)
const currentPage = computed(() => asyncDataResult.value?.currentPage)
const path = computed(() => asyncDataResult.value?.path)
const params = computed(() => asyncDataResult.value?.params)
const pageMode = computed(() => asyncDataResult.value?.mode)

// Only provided on a published application, where the page views are anonymous.
// A page is counted once when it opens, and not again when only the query string
// changes, because the query string isn't part of the page view.
onMounted(() => {
  if (currentPage.value) {
    nuxtApp.$capturePublishedPageView?.(currentPage.value)
  }
})
</script>
