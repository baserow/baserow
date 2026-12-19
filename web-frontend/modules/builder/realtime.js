import { ELEMENT_EVENTS } from '@baserow/modules/builder/enums'
import { generateHash } from '@baserow/modules/core/utils/hashing'
import { isSharedApplication } from '@baserow/modules/core/store/application'

/**
 * Returns the matching page and builder for a given page ID.
 * Checks both the selected page and the shared page.
 */
const getPageContext = (store, pageId) => {
  const selectedPage = store.getters['page/getSelected']
  const builder = store.getters['application/get'](selectedPage?.builder_id)
  if (!builder) return null // Sometimes we don't have the builder somehow

  const sharedPage = store.getters['page/getSharedPage'](builder)
  const pages = [selectedPage, sharedPage]
  const page = pages.find((p) => p?.id === pageId)
  if (!page) return null

  return { page, builder, pages }
}

/**
 * Returns the application, of any type, for a given application ID, or null when it
 * isn't loaded in the store. Used by the integration and user source realtime
 * handlers, which are scoped to the application rather than a page.
 */
const getApplicationContext = (store, applicationId) => {
  const application = store.getters['application/get'](applicationId)
  if (!application) return null
  return { application }
}

/**
 * Returns the shared application, of any workspace in the store, whose list holds
 * the integration, or undefined.
 */
const getSharedApplicationHoldingIntegration = (store, integrationId) => {
  return store.getters['workspace/getAll']
    .map((workspace) =>
      store.getters['application/getSharedApplication'](workspace)
    )
    .find(
      (application) =>
        application &&
        store.getters['integration/getIntegrations'](application).some(
          (integration) => integration.id === integrationId
        )
    )
}

/**
 * Returns the application of the workspace, its shared application included, whose
 * list holds the integration, or undefined.
 */
const getApplicationHoldingIntegration = (store, workspace, integrationId) => {
  return [
    ...store.getters['application/getAllOfWorkspace'](workspace),
    store.getters['application/getSharedApplication'](workspace),
  ].find((application) =>
    store.getters['integration/getIntegrations'](application).some(
      (integration) => integration.id === integrationId
    )
  )
}

/**
 * Re-dispatches the data sources using an integration of the application, so the
 * collection elements bound to them refresh. A workspace integration belongs to
 * the shared application, but every builder of the workspace can use it: only the
 * builder open in the editor has data sources on screen, so its data sources are
 * the ones looked up.
 */
const redispatchForIntegration = (
  store,
  application,
  integrationId,
  dispatched = null
) => {
  let builder = application
  if (isSharedApplication(application)) {
    const selectedPage = store.getters['page/getSelected']
    builder = store.getters['application/get'](selectedPage?.builder_id)
    if (builder?.workspace?.id !== application.workspace.id) {
      return
    }
  }
  if (builder?.type !== 'builder') return
  const key = `${builder.id}:${integrationId}`
  if (dispatched?.has(key)) return
  dispatched?.add(key)
  store.dispatch('dataSource/redispatchForIntegration', {
    builder,
    integrationId,
  })
}

const redispatchForAuthorizedIdentity = (
  store,
  { workspaceId, identityId }
) => {
  const builders = store.getters['application/getAll'].filter(
    (application) =>
      application.type === 'builder' &&
      application.workspace?.id === workspaceId
  )
  // The workspace integrations, which every builder of the workspace can use.
  const sharedApplication = store.getters['application/getSharedApplication']({
    id: workspaceId,
  })
  const applications = [...builders, sharedApplication].filter(Boolean)
  applications.forEach((application) => {
    application.integrations
      .filter(
        (integration) =>
          integration.type === 'local_baserow' &&
          integration.authorized_subject?.type === 'auth.User' &&
          integration.authorized_subject.id === identityId
      )
      .forEach((integration) => {
        redispatchForIntegration(store, application, integration.id)
      })
  })
}

/**
 * Coalesce invalidation events per store. Payloads, including legacy ones, only
 * supply IDs: REST responses decide what the current viewer may retain.
 * Events received during a fetch form a following batch rather than being lost.
 */
const createIntegrationRefresher = () => {
  const queues = new WeakMap()
  const delay = 50

  const queueTask = (pending, task) => {
    const existing = pending.get(task.key)
    if (existing) {
      task.integrationIds.forEach((id) => existing.integrationIds.add(id))
    } else {
      pending.set(task.key, task)
    }
  }

  const flush = async (store, queue) => {
    queue.timer = null
    queue.running = true
    const tasks = [...queue.pending.values()]
    const waiters = queue.waiters
    queue.pending.clear()
    queue.waiters = []
    const refreshed = []
    await Promise.all(
      tasks.map(async (task) => {
        // A route change or logout can unload the application during the debounce.
        const application = store.getters['application/get'](task.applicationId)
        if (!application) return
        try {
          const result = await store.dispatch(task.action, {
            application,
            ...(task.action === 'integration/fetchWorkspaceIntegrations'
              ? { force: true }
              : {}),
          })
          if (result !== null) refreshed.push(task)
        } catch (error) {
          // REST errors have the regular API handler; a later event or panel reload
          // retries the list. Never merge the event's unfiltered configuration.
          error.handler?.notifyIf()
        }
      })
    )
    const dispatched = new Set()
    for (const task of refreshed) {
      const application =
        task.action === 'integration/fetchWorkspaceIntegrations'
          ? store.getters['application/getSharedApplication']({
              id: task.workspaceId,
            })
          : store.getters['application/get'](task.applicationId)
      if (!application) continue
      for (const integrationId of task.integrationIds) {
        redispatchForIntegration(store, application, integrationId, dispatched)
      }
    }
    queue.running = false
    waiters.forEach((resolve) => resolve())
    if (queue.pending.size && queue.timer === null) {
      queue.timer = setTimeout(() => flush(store, queue), delay)
    }
  }

  return ({ store, app }, data) => {
    const integrationId = data.integration_id ?? data.integration?.id
    const applicationId =
      data.application_id ?? data.integration?.application_id
    if (!integrationId || !applicationId) return Promise.resolve()
    const current = store.getters['application/get'](applicationId)
    const previous = store.getters['application/get'](
      data.previous_application_id
    )
    const sharedHolder = getSharedApplicationHoldingIntegration(
      store,
      integrationId
    )
    const workspaceId =
      data.workspace_id ??
      current?.workspace?.id ??
      previous?.workspace?.id ??
      sharedHolder?.workspace?.id
    const workspace = workspaceId ? { id: workspaceId } : null
    const holder = workspace
      ? getApplicationHoldingIntegration(store, workspace, integrationId)
      : null
    const own = [current, previous, holder].filter(
      (application) => application && !isSharedApplication(application)
    )
    const refreshWorkspace =
      [current, previous, holder, sharedHolder].some(
        (application) => application && isSharedApplication(application)
      ) ||
      (!current && workspaceId)
    const tasks = new Map()
    for (const application of own) {
      queueTask(tasks, {
        key: `own:${application.id}`,
        action: 'integration/fetch',
        applicationId: application.id,
        workspaceId,
        integrationIds: new Set([integrationId]),
      })
    }
    if (refreshWorkspace && workspace) {
      const sharedApplication =
        store.getters['application/getSharedApplication'](workspace)
      const canManageWorkspace =
        app?.$hasPermission?.(
          'workspace.list_integrations',
          workspace,
          workspaceId
        ) === true
      if (sharedApplication && canManageWorkspace) {
        queueTask(tasks, {
          key: `own:${sharedApplication.id}`,
          action: 'integration/fetch',
          applicationId: sharedApplication.id,
          workspaceId,
          integrationIds: new Set([integrationId]),
        })
      } else {
        const consumers = store.getters['application/getAllOfWorkspace'](
          workspace
        )
          .filter(
            (application) =>
              !isSharedApplication(application) &&
              application._workspaceIntegrationTypes?.length !== 0
          )
          .filter(
            (application) =>
              !app?.$hasPermission ||
              app.$hasPermission(
                'application.list_integrations',
                application,
                workspaceId
              )
          )
        for (const application of consumers) {
          const signature = application._workspaceIntegrationTypes
            ? [...application._workspaceIntegrationTypes].sort().join(',')
            : application.type
          queueTask(tasks, {
            key: `workspace:${workspaceId}:${signature}`,
            action: 'integration/fetchWorkspaceIntegrations',
            applicationId: application.id,
            workspaceId,
            integrationIds: new Set([integrationId]),
          })
        }
      }
    }
    if (!tasks.size) return Promise.resolve()
    // Invalidate before any in-flight list response can commit stale metadata.
    const affectedIds = new Set(
      [applicationId, data.previous_application_id, holder?.id].filter(Boolean)
    )
    affectedIds.forEach((id) =>
      store.dispatch('integration/invalidate', { application: { id } })
    )
    let queue = queues.get(store)
    if (!queue) {
      queue = { pending: new Map(), waiters: [], timer: null, running: false }
      queues.set(store, queue)
    }
    tasks.forEach((task) => queueTask(queue.pending, task))
    const done = new Promise((resolve) => queue.waiters.push(resolve))
    if (!queue.running && queue.timer === null) {
      queue.timer = setTimeout(() => flush(store, queue), delay)
    }
    return done
  }
}

export const registerRealtimeEvents = (realtime) => {
  realtime.registerEvent('identity_created', ({ store }, data) => {
    redispatchForAuthorizedIdentity(store, {
      workspaceId: data.workspace_id,
      identityId: data.identity.id,
    })
  })

  realtime.registerEvent('identity_deleted', ({ store }, data) => {
    redispatchForAuthorizedIdentity(store, {
      workspaceId: data.workspace_id,
      identityId: data.identity_id,
    })
  })

  // Page events
  realtime.registerEvent('page_created', ({ store }, data) => {
    const builder = store.getters['application/get'](data.page.builder_id)
    store.dispatch('page/forceCreate', { builder, page: data.page })
  })

  realtime.registerEvent('page_updated', ({ store }, data) => {
    const builder = store.getters['application/get'](data.page.builder_id)
    if (builder !== undefined) {
      const page = store.getters['page/getAllPages'](builder).find(
        (p) => p.id === data.page.id
      )
      if (page !== undefined) {
        store.dispatch('page/forceUpdate', {
          builder,
          page,
          values: data.page,
        })
      }
    }
  })

  realtime.registerEvent('page_deleted', ({ store }, data) => {
    const builder = store.getters['application/get'](data.builder_id)
    if (builder !== undefined) {
      const page = store.getters['page/getAllPages'](builder).find(
        (p) => p.id === data.page_id
      )
      if (page !== undefined) {
        store.dispatch('page/forceDelete', {
          builder,
          page,
        })
      }
    }
  })

  realtime.registerEvent('pages_reordered', ({ store, app }, data) => {
    const builder = store.getters['application/getAll'].find(
      (application) => generateHash(application.id) === data.builder_id
    )
    if (builder !== undefined) {
      store.commit('page/ORDER_PAGES', {
        builder,
        order: data.order,
        isHashed: true,
      })
    }
  })

  // Element events
  realtime.registerEvent('element_created', ({ store }, data) => {
    const ctx = getPageContext(store, data.element.page_id)
    if (!ctx) return

    // Update the graph first so forceCreate's fallback sees the element already
    // in the correct position and skips the end-of-chain append.
    if (data.graph) {
      store.dispatch('page/forceUpdate', {
        page: ctx.page,
        values: { graph: data.graph },
      })
    }

    store.dispatch('element/forceCreate', {
      page: ctx.page,
      element: data.element,
    })
  })

  realtime.registerEvent('elements_created', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    if (data.graph) {
      store.dispatch('page/forceUpdate', {
        page: ctx.page,
        values: { graph: data.graph },
      })
    }

    for (const element of data.elements) {
      store.dispatch('element/forceCreate', {
        page: ctx.page,
        element,
      })
    }

    for (const workflowAction of data.workflow_actions || []) {
      store.dispatch('builderWorkflowAction/forceCreate', {
        page: ctx.page,
        workflowAction,
      })
    }
  })

  realtime.registerEvent('element_deleted', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    // Remove the deleted element and its whole subtree's records...
    const elementIds = data.element_ids ?? [data.element_id]
    for (const elementId of elementIds) {
      store.dispatch('element/forceDelete', {
        builder: ctx.builder,
        page: ctx.page,
        elementId,
      })
    }

    // ...then apply the relinked graph so the remaining siblings/children of the
    // deleted element stay connected (forceDelete doesn't touch the graph).
    if (data.graph) {
      store.dispatch('page/forceUpdate', {
        page: ctx.page,
        values: { graph: data.graph },
      })
    }
  })

  realtime.registerEvent('element_updated', ({ store }, { element }) => {
    const ctx = getPageContext(store, element.page_id)
    if (!ctx) return

    store.dispatch('element/forceUpdate', {
      builder: ctx.builder,
      page: ctx.page,
      element,
      values: element,
      viaRealtime: true,
    })
  })

  realtime.registerEvent('element_moved', ({ store }, data) => {
    // Cross-page move: the element (and any descendants that travelled with it)
    // left the source page for the target page. Relocate the records and apply
    // both pages' refreshed graphs. Same-page moves omit these fields.
    if (data.source_page_id != null && data.source_page_id !== data.page_id) {
      const sourceCtx = getPageContext(store, data.source_page_id)
      const targetCtx = getPageContext(store, data.page_id)

      // Remove the moved elements from the source page (only if it's loaded —
      // a client viewing another page won't have it) and refresh its graph.
      if (sourceCtx) {
        for (const element of data.elements) {
          store.dispatch('element/forceDelete', {
            builder: sourceCtx.builder,
            page: sourceCtx.page,
            elementId: element.id,
          })
        }
        // The moved elements' workflow actions travel with them, so remove them
        // from the source page too (their page foreign key now points elsewhere).
        for (const workflowAction of data.workflow_actions || []) {
          store.dispatch('builderWorkflowAction/forceDelete', {
            page: sourceCtx.page,
            workflowActionId: workflowAction.id,
          })
        }
        store.dispatch('page/forceUpdate', {
          page: sourceCtx.page,
          values: { graph: data.source_graph },
        })
      }

      // Add the moved elements to the target page. Apply the graph first so
      // forceCreate sees them already positioned and skips the root-chain append.
      if (targetCtx) {
        store.dispatch('page/forceUpdate', {
          page: targetCtx.page,
          values: { graph: data.graph },
        })
        for (const element of data.elements) {
          store.dispatch('element/forceCreate', {
            page: targetCtx.page,
            element,
          })
        }
        // Re-add the workflow actions on the target page so they stay associated
        // with their (now relocated) elements.
        for (const workflowAction of data.workflow_actions || []) {
          store.dispatch('builderWorkflowAction/forceCreate', {
            page: targetCtx.page,
            workflowAction,
          })
        }
      }
      return
    }

    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('page/forceUpdate', {
      page: ctx.page,
      values: { graph: data.graph },
    })
    store.dispatch('element/refreshCachedValues', { page: ctx.page })
  })

  realtime.registerEvent('elements_moved', ({ store }, { page_id, graph }) => {
    const ctx = getPageContext(store, page_id)
    if (!ctx) return

    store.dispatch('page/forceUpdate', { page: ctx.page, values: { graph } })
    store.dispatch('element/refreshCachedValues', { page: ctx.page })
  })

  // Data source events
  realtime.registerEvent('data_source_created', ({ store }, data) => {
    const ctx = getPageContext(store, data.data_source.page_id)
    if (!ctx) return

    store.dispatch('dataSource/forceCreate', {
      page: ctx.page,
      dataSource: data.data_source,
      beforeId: data.before_id,
    })
  })

  realtime.registerEvent('data_source_updated', ({ store }, data) => {
    const ctx = getPageContext(store, data.data_source.page_id)
    if (!ctx) return

    const dataSource = store.getters['dataSource/getPagesDataSourceById'](
      ctx.pages,
      data.data_source.id
    )
    if (!dataSource) return

    // The data source may currently live on a different page than the event's
    // page_id (e.g. sharing/un-sharing — including via undo/redo — moves it
    // between a content page and the shared page). Relocate it to the destination
    // page first, otherwise forceUpdate would duplicate it across both page lists.
    if (dataSource.page_id !== data.data_source.page_id) {
      const sourcePage = ctx.pages.find((p) => p?.id === dataSource.page_id)
      if (sourcePage) {
        store.dispatch('dataSource/forcePageMove', {
          pageSource: sourcePage,
          pageDest: ctx.page,
          dataSourceId: dataSource.id,
        })
      }
    }

    store.dispatch('dataSource/forceUpdate', {
      page: ctx.page,
      dataSource,
      values: data.data_source,
    })

    // Collection elements bound to the data source must fetch their content
    // again, e.g. after Kuma changed its filters.
    store.dispatch('element/emitElementEvent', {
      event: ELEMENT_EVENTS.DATA_SOURCE_AFTER_UPDATE,
      elements: ctx.pages
        .filter(Boolean)
        .flatMap((page) => store.getters['element/getElementsOrdered'](page)),
      dataSourceId: dataSource.id,
      builder: ctx.builder,
    })
  })

  realtime.registerEvent('data_source_deleted', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('dataSource/forceDelete', {
      page: ctx.page,
      dataSourceId: data.data_source_id,
    })
  })

  const refreshIntegrations = createIntegrationRefresher()
  for (const type of [
    'integration_invalidated',
    'integration_created',
    'integration_updated',
    'integration_deleted',
  ]) {
    realtime.registerEvent(type, refreshIntegrations)
  }

  // User source events
  realtime.registerEvent('user_source_created', ({ store }, data) => {
    const ctx = getApplicationContext(store, data.user_source.application_id)
    if (!ctx) return

    store.dispatch('userSource/forceCreate', {
      application: ctx.application,
      userSource: data.user_source,
      beforeId: data.before_id,
    })
  })

  realtime.registerEvent('user_source_updated', ({ store }, data) => {
    const ctx = getApplicationContext(store, data.user_source.application_id)
    if (!ctx) return

    const userSource = store.getters['userSource/getUserSourceById'](
      ctx.application,
      data.user_source.id
    )
    if (!userSource) return

    store.dispatch('userSource/forceUpdate', {
      application: ctx.application,
      userSource,
      values: data.user_source,
    })
  })

  realtime.registerEvent('user_source_deleted', ({ store }, data) => {
    const ctx = getApplicationContext(store, data.application_id)
    if (!ctx) return

    store.dispatch('userSource/forceDelete', {
      application: ctx.application,
      userSourceId: data.user_source_id,
    })
  })

  // Workflow action events
  realtime.registerEvent('workflow_action_created', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('builderWorkflowAction/forceCreate', {
      page: ctx.page,
      workflowAction: data.workflow_action,
    })
  })

  realtime.registerEvent('workflow_action_updated', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('builderWorkflowAction/forceUpdate', {
      page: ctx.page,
      workflowAction: data.workflow_action,
      values: data.workflow_action,
      viaRealtime: true,
    })
  })

  realtime.registerEvent('workflow_action_deleted', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('builderWorkflowAction/forceDelete', {
      page: ctx.page,
      workflowActionId: data.workflow_action_id,
    })
  })

  realtime.registerEvent('workflow_actions_reordered', ({ store }, data) => {
    const ctx = getPageContext(store, data.page_id)
    if (!ctx) return

    store.dispatch('builderWorkflowAction/forceOrder', {
      page: ctx.page,
      order: data.order,
      // Scope the reorder to the element the actions belong to, so another
      // element's actions aren't reshuffled.
      elementId: data.element_id,
    })
  })

  // Theme events
  realtime.registerEvent('theme_updated', ({ store }, data) => {
    const builder = store.getters['application/get'](data.builder_id)
    if (!builder) return

    store.dispatch('theme/forceUpdate', {
      builder,
      values: data.properties,
    })
  })
}
