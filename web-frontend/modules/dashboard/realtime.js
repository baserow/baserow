// The store prefixes of the dashboards on screen: the dashboard page's ('')
// while it's open, and those of dashboards shown elsewhere, like in docs
// pages. Events go to each one showing the event's dashboard.
export const dashboardStorePrefixes = new Set()

const forEachDashboardStore = (store, dashboardId, callback) =>
  Promise.all(
    [...dashboardStorePrefixes]
      .map((prefix) => `${prefix}dashboardApplication/`)
      .filter(
        (module) => store.getters[`${module}getDashboardId`] === dashboardId
      )
      .map((module) => callback(module))
  )

export const registerRealtimeEvents = (realtime) => {
  realtime.registerEvent('widget_created', ({ store }, data) => {
    const dashboardId = data.dashboard_id
    return forEachDashboardStore(store, dashboardId, async (module) => {
      await store.dispatch(`${module}handleNewWidgetCreated`, data.widget)
      if (dashboardId !== store.getters[`${module}getDashboardId`]) {
        return
      }
      await Promise.allSettled([
        store.dispatch(`${module}fetchWidgets`, dashboardId),
        store.dispatch(`${module}fetchNewDataSources`, dashboardId),
      ])
    })
  })
  realtime.registerEvent('widget_updated', ({ store }, data) =>
    forEachDashboardStore(store, data.dashboard_id, (module) =>
      store
        .dispatch(`${module}handleWidgetUpdated`, data.widget)
        .catch(() => {})
    )
  )
  realtime.registerEvent('widget_deleted', ({ store }, data) =>
    forEachDashboardStore(store, data.dashboard_id, (module) =>
      store
        .dispatch(`${module}handleWidgetDeleted`, data.widget.id)
        .catch(() => {})
    )
  )
  realtime.registerEvent('widgets_layout_updated', ({ store }, data) =>
    forEachDashboardStore(store, data.dashboard_id, (module) =>
      store.dispatch(`${module}handleWidgetsLayoutUpdated`)
    )
  )
  realtime.registerEvent('data_source_updated', ({ store }, data) =>
    forEachDashboardStore(store, data.dashboard_id, (module) =>
      store
        .dispatch(`${module}handleDataSourceUpdated`, data.data_source)
        .catch(() => {})
    )
  )
}
