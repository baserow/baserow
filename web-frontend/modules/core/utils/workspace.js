import { isAdminRoute } from '@baserow/modules/core/adminTypes'
import { SIDEBAR_TYPES } from '@baserow/modules/core/utils/constants'
import { ConcurrentPriorityTaskQueue } from '@baserow/modules/core/utils/queue'

/**
 * The workspace a route explicitly points to. Pages can opt out or change the param
 * by doing: `definePageMeta({ useRouteWorkspaceParam: 'none' })`.
 *
 * @param {object} route The route to read the workspace of.
 * @returns {number|null} The workspace id, or `null` when the route names none.
 */
export const getRouteWorkspaceId = (route) => {
  const param = route.meta.useRouteWorkspaceParam ?? 'workspaceId'
  const workspaceId = parseInt(route.params[param], 10)
  return Number.isNaN(workspaceId) ? null : workspaceId
}

/**
 * Whether the page shows the selected workspace: only the `app` layout does, in
 * its workspace sidebar and outside of the admin pages.
 *
 * @param {object} app The app holding the registry.
 * @param {object} route The route of the page.
 * @returns {boolean} `true` when the selected workspace is the one of the page.
 */
const showsSelectedWorkspace = (app, route) =>
  route.meta.layout === 'app' &&
  (route.meta.sidebarType ?? SIDEBAR_TYPES.WORKSPACE) ===
    SIDEBAR_TYPES.WORKSPACE &&
  !isAdminRoute(app.$registry, route)

/**
 * The workspace a page is shown in. A route that points to a workspace decides,
 * because pages select their workspace without blocking the navigation, so the
 * selected one can still be the workspace that was left. It only counts when the
 * user has that workspace, so an id that can't be opened is never reported. The
 * selected workspace is kept when leaving it, so it only counts on a page that
 * shows it.
 *
 * @param {object} app The app holding the store and the registry.
 * @param {object} route The route of the page.
 * @returns {number|null} The workspace id, or `null` outside of a workspace.
 */
export const getPageWorkspaceId = (app, route) => {
  const routeWorkspaceId = getRouteWorkspaceId(route)
  if (routeWorkspaceId !== null) {
    return app.$store.getters['workspace/get'](routeWorkspaceId)?.id ?? null
  }
  return showsSelectedWorkspace(app, route)
    ? (app.$store.getters['workspace/getSelected']?.id ?? null)
    : null
}

export const canListIdentities = (app, workspace) =>
  app.$hasPermission('workspace.list_identities', workspace, workspace.id)

export const getWorkspaceMembersCount = (workspace, canListIdentities) =>
  (workspace.users?.length || 0) +
  (canListIdentities ? workspace.identities_count || 0 : 0)

/**
 * Fetches the workspaces and applications of the authenticated user if that hasn't
 * happened yet, and selects the provided workspace if it exists. Shared by the
 * `workspacesAndApplications` middleware and the pages that fetch them without
 * blocking the navigation, so that the workspace of the route is selected
 * regardless of which page loaded them first.
 */
export const fetchWorkspacesAndApplications = async (nuxtApp, workspaceId) => {
  const store = nuxtApp.$store

  if (!store.getters['workspace/isLoaded']) {
    await store.dispatch('workspace/fetchAll')

    const workspaces = store.getters['workspace/getAll']
    const workspaceExists =
      workspaces.find((w) => w.id === workspaceId) !== undefined

    if (workspaceExists) {
      try {
        await store.dispatch('workspace/selectById', workspaceId)
      } catch {}
    }
  }

  if (!store.getters['application/isLoaded']) {
    await store.dispatch('application/fetchAll')
  }
}

// A burst of requests hits the concurrency limit of the API, so the permissions
// of many workspaces are fetched a few at a time.
const permissionsQueue = new ConcurrentPriorityTaskQueue({ concurrency: 3 })

/**
 * Fetches the permissions of the workspaces that don't have them yet. A failure
 * is ignored, so that the global permissions are used for that workspace and the
 * backend checks again.
 */
export const fetchPermissionsOfWorkspaces = (store, workspaces) =>
  Promise.all(
    workspaces
      .filter((workspace) => !workspace._.permissionsLoaded)
      .map((workspace) =>
        permissionsQueue
          .add(() => store.dispatch('workspace/fetchPermissions', workspace))
          .catch(() => {})
      )
  )
