import { WidgetDataProviderType } from '@baserow/modules/dashboard/dataProviderTypes'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import flushPromises from 'flush-promises'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import {
  actions,
  getters,
  mutations,
  prioritizeDataSources,
  state as createState,
} from '@baserow/modules/dashboard/store/dashboardApplication'
import DataSourceService from '@baserow/modules/dashboard/services/dataSource'
import PublicDashboardService from '@baserow/modules/dashboard/services/publicDashboard'
import WidgetService from '@baserow/modules/dashboard/services/widget'
import DashboardWidget from '@baserow/modules/dashboard/components/widget/DashboardWidget'
import DashboardTemplate from '@baserow/modules/dashboard/components/DashboardTemplate'

vi.mock('@baserow/modules/dashboard/services/dataSource', () => ({
  default: vi.fn(),
}))

vi.mock('@baserow/modules/dashboard/services/widget', () => ({
  default: vi.fn(),
}))

vi.mock('@baserow/modules/dashboard/services/publicDashboard', () => ({
  default: vi.fn(),
}))

const { getToken, setToken } = vi.hoisted(() => ({
  getToken: vi.fn(),
  setToken: vi.fn(),
}))

vi.mock('@baserow/modules/core/utils/auth', async (importOriginal) => ({
  ...(await importOriginal()),
  getToken,
  setToken,
}))

const providerRegistry = {
  get: () => ({ prepareResult: async () => {} }),
  getAll: () => [new WidgetDataProviderType({ app: {} })],
}

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((promiseResolve, promiseReject) => {
    resolve = promiseResolve
    reject = promiseReject
  })

  return { promise, resolve, reject }
}

const createDashboardState = (dashboardId = 42) => {
  const dashboardState = createState()
  mutations.SET_DASHBOARD_ID(dashboardState, dashboardId)
  return dashboardState
}

const applyCommit = (dashboardState) => {
  return vi.fn((mutation, payload) => {
    mutations[mutation](dashboardState, payload)
  })
}

describe('Dashboard application store', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  test('fetchNewDataSources waits for every data source to be dispatched', async () => {
    const dashboardState = createDashboardState()
    const dataSource = { id: 1 }
    const getAllDataSources = vi.fn().mockResolvedValue({
      data: [dataSource],
    })
    DataSourceService.mockReturnValue({ getAllDataSources })

    let resolveDispatch
    const dispatchPromise = new Promise((resolve) => {
      resolveDispatch = resolve
    })
    const dispatch = vi.fn().mockReturnValue(dispatchPromise)
    const commit = applyCommit(dashboardState)
    const getters = {
      getDataSourceById: (dataSourceId) => {
        return dashboardState.dataSources.find(
          (existingDataSource) => existingDataSource.id === dataSourceId
        )
      },
    }

    const fetchPromise = actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch, getters },
      42
    )

    await vi.waitFor(() => {
      expect(dispatch).toHaveBeenCalledWith(
        'dispatchDataSource',
        expect.objectContaining({ dataSourceId: 1 })
      )
    })

    let completed = false
    void fetchPromise.then(() => {
      completed = true
    })
    await Promise.resolve()
    expect(completed).toBe(false)

    resolveDispatch()
    await fetchPromise

    expect(dashboardState.dataSources).toEqual([dataSource])
  })

  test('renders widgets before their data sources finish loading', async () => {
    const dashboardState = createDashboardState()
    const widgetRequest = deferred()
    const dataSourceRequest = deferred()
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn((action) => {
      if (action === 'fetchWidgets') return widgetRequest.promise
      if (action === 'fetchNewDataSources') return dataSourceRequest.promise
      throw new Error(`Unexpected action: ${action}`)
    })

    const fetch = actions.fetchInitial.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      { dashboardId: 42, forEditing: false }
    )
    expect(dashboardState.loading).toBe(true)
    widgetRequest.resolve([])
    await vi.waitFor(() => expect(dashboardState.loading).toBe(false))
    expect(dispatch).toHaveBeenCalledWith('fetchNewDataSources', 42)
    dataSourceRequest.resolve([])
    await fetch
  })

  test('deleteWidget reloads the canonical widget layout after deletion', async () => {
    const dashboardState = createDashboardState()
    const deleteWidget = vi.fn().mockResolvedValue()
    WidgetService.mockReturnValue({ delete: deleteWidget })
    const dispatch = vi.fn().mockResolvedValue()
    const commit = applyCommit(dashboardState)

    await actions.deleteWidget.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      1
    )

    expect(deleteWidget).toHaveBeenCalledWith(1)
    expect(dispatch).toHaveBeenCalledWith('fetchWidgets', 42)
  })

  test('fetchWidgets replaces the current widgets with the filtered API result', async () => {
    const dashboardState = createDashboardState()
    const widgets = [
      { id: 2, grid_x: 2, grid_y: 0, grid_width: 4, grid_height: 4 },
    ]
    const getAllWidgets = vi.fn().mockResolvedValue({ data: widgets })
    WidgetService.mockReturnValue({ getAllWidgets })
    const commit = applyCommit(dashboardState)

    const result = await actions.fetchWidgets.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit },
      42
    )

    expect(getAllWidgets).toHaveBeenCalledWith(42)
    expect(dashboardState.widgets).toEqual(widgets)
    expect(result).toEqual(widgets)
  })

  test('prioritizes data sources by their first widget position', () => {
    const dataSources = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }]
    const widgets = [
      { data_source_id: 2, grid_x: 1, grid_y: 1 },
      { data_source_id: 3, grid_x: 2, grid_y: 0 },
      { data_source_id: 2, grid_x: 0, grid_y: 0 },
    ]

    expect(prioritizeDataSources(dataSources, widgets)).toEqual([
      { id: 2 },
      { id: 3 },
      { id: 1 },
      { id: 4 },
    ])
  })

  test('limits concurrent data source dispatches using runtime config', async () => {
    const dashboardState = createDashboardState()
    dashboardState.widgets = [
      { data_source_id: 3, grid_x: 0, grid_y: 0 },
      { data_source_id: 2, grid_x: 0, grid_y: 1 },
      { data_source_id: 1, grid_x: 0, grid_y: 2 },
    ]
    const dataSources = [{ id: 1 }, { id: 2 }, { id: 3 }]
    const requests = Object.fromEntries(
      dataSources.map(({ id }) => [id, deferred()])
    )
    const started = []
    const dispatchDataSource = vi.fn((dataSourceId) => {
      started.push(dataSourceId)
      return requests[dataSourceId].promise
    })
    DataSourceService.mockReturnValue({
      getAllDataSources: vi.fn().mockResolvedValue({ data: dataSources }),
      dispatch: dispatchDataSource,
    })
    const commit = applyCommit(dashboardState)
    const actionContext = {
      state: dashboardState,
      commit,
      getters: { getDataSourceById: () => undefined },
    }
    const dispatch = vi.fn((action, payload) => {
      if (action !== 'dispatchDataSource') {
        throw new Error(`Unexpected action: ${action}`)
      }
      return actions.dispatchDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
          $config: {
            public: { baserowDashboardDataSourceDispatchConcurrency: '2' },
          },
        },
        actionContext,
        payload
      )
    })

    const fetch = actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
        $config: {
          public: { baserowDashboardDataSourceDispatchConcurrency: '2' },
        },
      },
      {
        state: dashboardState,
        commit,
        dispatch,
        getters: actionContext.getters,
      },
      42
    )

    await vi.waitFor(() => expect(started).toEqual([3, 2]))
    requests[3].resolve()
    await vi.waitFor(() => expect(started).toEqual([3, 2, 1]))
    requests[2].resolve()
    requests[1].resolve()
    await fetch
  })

  test('updateWidgetLayout merges canonical geometry into existing widgets', async () => {
    const dashboardState = createDashboardState()
    dashboardState.widgets = [
      {
        id: 1,
        title: 'Revenue',
        type: 'chart',
        data_source_id: 7,
        grid_x: 0,
        grid_y: 0,
        grid_width: 6,
        grid_height: 4,
      },
    ]
    const canonicalLayout = [
      { id: 1, grid_x: 2, grid_y: 3, grid_width: 4, grid_height: 5 },
    ]
    const updateLayout = vi.fn().mockResolvedValue({ data: canonicalLayout })
    WidgetService.mockReturnValue({ updateLayout })
    const commit = applyCommit(dashboardState)

    const result = await actions.updateWidgetLayout.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit },
      { dashboardId: 42, layout: canonicalLayout }
    )

    expect(updateLayout).toHaveBeenCalledWith(42, canonicalLayout)
    expect(dashboardState.widgets).toEqual([
      {
        id: 1,
        title: 'Revenue',
        type: 'chart',
        data_source_id: 7,
        grid_x: 2,
        grid_y: 3,
        grid_width: 4,
        grid_height: 5,
      },
    ])
    expect(result).toEqual(canonicalLayout)
  })

  test('keeps only the latest concurrent widget fetch', async () => {
    const dashboardState = createDashboardState()
    const firstRequest = deferred()
    const secondRequest = deferred()
    const getAllWidgets = vi
      .fn()
      .mockReturnValueOnce(firstRequest.promise)
      .mockReturnValueOnce(secondRequest.promise)
    WidgetService.mockReturnValue({ getAllWidgets })
    const commit = applyCommit(dashboardState)
    const context = { state: dashboardState, commit }

    const firstFetch = actions.fetchWidgets.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      42
    )
    const secondFetch = actions.fetchWidgets.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      42
    )

    const newestWidgets = [{ id: 2, title: 'Newest' }]
    secondRequest.resolve({ data: newestWidgets })
    await secondFetch
    firstRequest.resolve({ data: [{ id: 1, title: 'Stale' }] })
    await firstFetch

    expect(dashboardState.widgets).toEqual(newestWidgets)
  })

  test('ignores a widget response received after dashboard navigation', async () => {
    const dashboardState = createDashboardState()
    const request = deferred()
    WidgetService.mockReturnValue({
      getAllWidgets: vi.fn().mockReturnValue(request.promise),
    })
    const commit = applyCommit(dashboardState)

    const fetchPromise = actions.fetchWidgets.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit },
      42
    )
    mutations.RESET(dashboardState)
    mutations.SET_DASHBOARD_ID(dashboardState, 99)
    request.resolve({ data: [{ id: 1, title: 'Old dashboard' }] })
    await fetchPromise

    expect(dashboardState.dashboardId).toBe(99)
    expect(dashboardState.widgets).toEqual([])
  })

  test.each([42, 99])(
    'ignores data sources after resetting to dashboard %s',
    async (nextDashboardId) => {
      const dashboardState = createDashboardState()
      const request = deferred()
      DataSourceService.mockReturnValue({
        getAllDataSources: vi.fn().mockReturnValue(request.promise),
      })
      const commit = applyCommit(dashboardState)
      const dispatch = vi.fn().mockResolvedValue()

      const fetchPromise = actions.fetchNewDataSources.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        {
          state: dashboardState,
          commit,
          dispatch,
          getters: { getDataSourceById: () => undefined },
        },
        42
      )
      mutations.RESET(dashboardState)
      mutations.SET_DASHBOARD_ID(dashboardState, nextDashboardId)
      request.resolve({ data: [{ id: 7, name: 'Old dashboard source' }] })
      await fetchPromise

      expect(dashboardState.dataSources).toEqual([])
      expect(dispatch).not.toHaveBeenCalled()
    }
  )

  test('dispatches data for the latest concurrent data source fetch', async () => {
    const dashboardState = createDashboardState()
    const firstDispatch = deferred()
    const dataSource = { id: 7, name: 'Source' }
    const getAllDataSources = vi.fn().mockResolvedValue({ data: [dataSource] })
    DataSourceService.mockReturnValue({ getAllDataSources })
    const commit = applyCommit(dashboardState)
    let dispatchCount = 0
    const dispatch = vi.fn().mockImplementation((action, request) => {
      if (action === 'dispatchDataSource') {
        dispatchCount += 1
        if (dispatchCount === 1) {
          mutations.UPDATE_DATA(dashboardState, {
            dataSourceId: request.dataSourceId,
            values: null,
          })
          return firstDispatch.promise
        }
        mutations.UPDATE_DATA(dashboardState, {
          dataSourceId: request.dataSourceId,
          values: { count: 1 },
        })
      }
      return Promise.resolve()
    })
    const getters = {
      getDataSourceById: (id) =>
        dashboardState.dataSources.find((source) => source.id === id),
    }
    const context = { state: dashboardState, commit, dispatch, getters }

    const firstFetch = actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      42
    )
    await vi.waitFor(() => expect(dispatch).toHaveBeenCalledTimes(1))
    const secondFetch = actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      42
    )
    await secondFetch
    firstDispatch.resolve()
    await firstFetch

    expect(dispatch).toHaveBeenCalledTimes(2)
    expect(dispatch).toHaveBeenLastCalledWith(
      'dispatchDataSource',
      expect.objectContaining({ dataSourceId: 7 })
    )
    expect(dashboardState.data[7]).toEqual({ count: 1 })
  })

  test('keeps concurrent dispatches for different data sources independent', async () => {
    const dashboardState = createDashboardState()
    dashboardState.dataSources = [{ id: 1 }, { id: 2 }]
    const firstRequest = deferred()
    const secondRequest = deferred()
    const dispatchDataSource = vi.fn((dataSourceId) => {
      return dataSourceId === 1 ? firstRequest.promise : secondRequest.promise
    })
    DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn((action, payload) => {
      if (action === 'dispatchDataSource') {
        return actions.dispatchDataSource.call(
          {
            $client: {},
            $registry: providerRegistry,
          },
          { state: dashboardState, commit },
          payload
        )
      }
      return Promise.resolve()
    })

    const firstUpdate = actions.handleDataSourceUpdated(
      { state: dashboardState, commit, dispatch },
      { id: 1, name: 'First source' }
    )
    const secondUpdate = actions.handleDataSourceUpdated(
      { state: dashboardState, commit, dispatch },
      { id: 2, name: 'Second source' }
    )

    secondRequest.resolve({ data: { result: 'second' } })
    await secondUpdate
    firstRequest.resolve({ data: { result: 'first' } })
    await firstUpdate

    expect(dispatchDataSource).toHaveBeenCalledTimes(2)
    expect(dashboardState.data).toEqual({
      1: { result: 'first', _loaded: true },
      2: { result: 'second', _loaded: true },
    })
  })

  test.each([{ result: 0 }, { result: null }, { results: [] }])(
    'keeps previous data during dispatch and replaces it with %j',
    async (newData) => {
      const dashboardState = createDashboardState()
      dashboardState.dataSources = [{ id: 1 }]
      const request = deferred()
      DataSourceService.mockReturnValue({ dispatch: () => request.promise })
      const context = {
        state: dashboardState,
        commit: applyCommit(dashboardState),
      }
      const client = { $client: {}, $registry: providerRegistry }
      const initial = actions.dispatchDataSource.call(client, context, 1)
      expect(dashboardState.data[1]).toEqual({ _loading: true })
      request.resolve({ data: { result: 42 } })
      await initial

      const refresh = deferred()
      DataSourceService.mockReturnValue({ dispatch: () => refresh.promise })
      const pending = actions.dispatchDataSource.call(client, context, 1)
      expect(dashboardState.data[1]).toEqual({
        result: 42,
        _loaded: true,
        _loading: true,
      })
      refresh.resolve({ data: newData })
      await pending
      expect(dashboardState.data[1]).toEqual({ ...newData, _loaded: true })
    }
  )
  test('waits for result formatting dependencies before publishing dashboard data', async () => {
    const dashboardState = createDashboardState()
    dashboardState.dataSources = [
      { id: 1, type: 'local_baserow_aggregate_rows' },
    ]
    const prepared = deferred()
    const prepareResult = vi.fn(() => prepared.promise)
    DataSourceService.mockReturnValue({
      dispatch: vi.fn().mockResolvedValue({ data: { result: '30' } }),
    })
    const dispatch = actions.dispatchDataSource.call(
      {
        $client: {},
        $registry: { ...providerRegistry, get: () => ({ prepareResult }) },
      },
      { state: dashboardState, commit: applyCommit(dashboardState) },
      1
    )
    await vi.waitFor(() => expect(prepareResult).toHaveBeenCalledOnce())
    expect(dashboardState.data[1]).toEqual({ _loading: true })
    prepared.resolve()
    await dispatch
    expect(dashboardState.data[1]).toEqual({ result: '30', _loaded: true })
  })

  test('ignores an obsolete dispatch response for the same data source', async () => {
    const dashboardState = createDashboardState()
    dashboardState.dataSources = [{ id: 1 }]
    const firstRequest = deferred()
    const secondRequest = deferred()
    const dispatchDataSource = vi
      .fn()
      .mockReturnValueOnce(firstRequest.promise)
      .mockReturnValueOnce(secondRequest.promise)
    DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
    const commit = applyCommit(dashboardState)
    const context = { state: dashboardState, commit }

    const firstDispatch = actions.dispatchDataSource.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      1
    )
    await vi.waitFor(() => expect(dispatchDataSource).toHaveBeenCalledOnce())
    const secondDispatch = actions.dispatchDataSource.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      context,
      1
    )

    secondRequest.resolve({ data: { result: 'newest' } })
    await secondDispatch
    firstRequest.resolve({ data: { result: 'stale' } })
    await firstDispatch

    expect(dashboardState.data[1]).toEqual({ result: 'newest', _loaded: true })
  })

  test('retries a throttled dispatch after the retry-after delay', async () => {
    vi.useFakeTimers()
    try {
      const dashboardState = createDashboardState()
      dashboardState.dataSources = [{ id: 1 }]
      const throttled = {
        response: { status: 429, headers: { 'retry-after': '1' } },
      }
      const dispatchDataSource = vi
        .fn()
        .mockRejectedValueOnce(throttled)
        .mockResolvedValueOnce({ data: { result: 'retried' } })
      DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
      const commit = applyCommit(dashboardState)

      const dispatch = actions.dispatchDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit },
        1
      )
      await vi.advanceTimersByTimeAsync(999)
      expect(dispatchDataSource).toHaveBeenCalledOnce()

      await vi.advanceTimersByTimeAsync(1)
      await dispatch

      expect(dispatchDataSource).toHaveBeenCalledTimes(2)
      expect(dashboardState.data[1]).toEqual({
        result: 'retried',
        _loaded: true,
      })
    } finally {
      vi.useRealTimers()
    }
  })

  test('stops retrying a throttled dispatch after the dashboard changes', async () => {
    vi.useFakeTimers()
    try {
      const dashboardState = createDashboardState()
      dashboardState.dataSources = [{ id: 1 }]
      const throttled = {
        response: { status: 429, headers: { 'retry-after': '1' } },
      }
      const dispatchDataSource = vi.fn().mockRejectedValue(throttled)
      DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
      const commit = applyCommit(dashboardState)

      const dispatch = actions.dispatchDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit },
        1
      )
      await vi.advanceTimersByTimeAsync(0)
      mutations.RESET(dashboardState)
      mutations.SET_DASHBOARD_ID(dashboardState, 99)
      await vi.advanceTimersByTimeAsync(1000)
      await dispatch

      expect(dispatchDataSource).toHaveBeenCalledOnce()
      expect(dashboardState.data).toEqual({})
    } finally {
      vi.useRealTimers()
    }
  })

  test('cancels unstarted dispatches after the dashboard changes', async () => {
    const dashboardState = createDashboardState()
    dashboardState.dataSources = [{ id: 1 }, { id: 2 }, { id: 3 }]
    const activeRequest = deferred()
    const dispatchDataSource = vi.fn().mockReturnValue(activeRequest.promise)
    DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
    const commit = applyCommit(dashboardState)
    const context = { state: dashboardState, commit }
    const app = {
      $client: {},
      $registry: providerRegistry,
      $config: {
        public: { baserowDashboardDataSourceDispatchConcurrency: '1' },
      },
    }

    const dispatches = [1, 2, 3].map((dataSourceId) =>
      actions.dispatchDataSource.call(app, context, dataSourceId)
    )
    await vi.waitFor(() => expect(dispatchDataSource).toHaveBeenCalledOnce())

    mutations.RESET(dashboardState)
    mutations.SET_DASHBOARD_ID(dashboardState, 99)
    activeRequest.resolve({ data: { result: 'old dashboard' } })
    await Promise.all(dispatches)

    expect(dispatchDataSource).toHaveBeenCalledOnce()
    expect(dashboardState.data).toEqual({})
  })

  test('marks a data source as failed after bounded throttle retries', async () => {
    vi.useFakeTimers()
    try {
      const dashboardState = createDashboardState()
      dashboardState.dataSources = [{ id: 1 }]
      const throttled = {
        response: { status: 429, headers: { 'retry-after': '0' } },
      }
      const dispatchDataSource = vi.fn().mockRejectedValue(throttled)
      DataSourceService.mockReturnValue({ dispatch: dispatchDataSource })
      const commit = applyCommit(dashboardState)

      const dispatch = actions.dispatchDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit },
        1
      )
      await vi.runAllTimersAsync()
      await dispatch

      expect(dispatchDataSource).toHaveBeenCalledTimes(4)
      expect(dashboardState.data[1]).toEqual({ _error: true })
    } finally {
      vi.useRealTimers()
    }
  })

  test('does not restore data from a dispatch completed after source removal', async () => {
    const dashboardState = createDashboardState()
    dashboardState.dataSources = [{ id: 1 }]
    dashboardState.data = { 1: { result: 'existing' } }
    const dispatchRequest = deferred()
    DataSourceService.mockReturnValue({
      dispatch: vi.fn().mockReturnValue(dispatchRequest.promise),
      getAllDataSources: vi.fn().mockResolvedValue({ data: [] }),
    })
    const commit = applyCommit(dashboardState)

    const pendingDispatch = actions.dispatchDataSource.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit },
      1
    )
    await actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      {
        state: dashboardState,
        commit,
        dispatch: vi.fn(),
        getters: {
          getDataSourceById: (id) =>
            dashboardState.dataSources.find((source) => source.id === id),
        },
      },
      42
    )

    dispatchRequest.resolve({ data: { result: 'stale' } })
    await pendingDispatch

    expect(dashboardState.dataSources).toEqual([])
    expect(dashboardState.data).toEqual({})
  })

  test('keeps a successful data source update authoritative over a concurrent collection dispatch', async () => {
    const dashboardState = createDashboardState()
    const dataSourceId = 7
    const widget = { id: 12, type: 'chart', data_source_id: dataSourceId }
    const previousData = { result: 'previous' }
    const collectionDataSource = { id: dataSourceId, name: 'Before update' }
    const updatedDataSource = { id: dataSourceId, name: 'After update' }
    dashboardState.dataSources = [collectionDataSource]
    dashboardState.data = { [dataSourceId]: previousData }

    const updateRequest = deferred()
    const collectionDispatchRequest = deferred()
    const update = vi.fn().mockReturnValue(updateRequest.promise)
    const getAllDataSources = vi.fn().mockResolvedValue({
      data: [collectionDataSource],
    })
    const dispatchDataSource = vi
      .fn()
      .mockReturnValueOnce(collectionDispatchRequest.promise)
      .mockResolvedValueOnce({ data: { result: 'updated' } })
    DataSourceService.mockReturnValue({
      update,
      getAllDataSources,
      dispatch: dispatchDataSource,
    })

    const dataSourceUpdated = vi.fn().mockResolvedValue()
    const $registry = {
      getAll: () => [new WidgetDataProviderType({ app: {} })],
      get: vi.fn().mockReturnValue({ dataSourceUpdated }),
    }
    const commit = applyCommit(dashboardState)
    const getters = {
      getDataSourceById: (id) =>
        dashboardState.dataSources.find((source) => source.id === id),
    }
    const dispatch = vi.fn((action, payload) => {
      if (action === 'dispatchDataSource') {
        return actions.dispatchDataSource.call(
          {
            $client: {},
            $registry: providerRegistry,
          },
          { state: dashboardState, commit },
          payload
        )
      }
      return Promise.resolve()
    })

    const updatePromise = actions.updateDataSource.call(
      { $client: {}, $registry },
      { state: dashboardState, commit, dispatch },
      {
        dataSourceId,
        values: { name: 'After update' },
        widget,
      }
    )
    await vi.waitFor(() => expect(update).toHaveBeenCalledOnce())

    const collectionPromise = actions.fetchNewDataSources.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch, getters },
      42
    )
    await vi.waitFor(() => expect(dispatchDataSource).toHaveBeenCalledOnce())

    updateRequest.resolve({ data: updatedDataSource })
    await updatePromise

    expect(dataSourceUpdated).toHaveBeenCalledWith(widget, updatedDataSource)
    expect(dispatchDataSource).toHaveBeenCalledTimes(2)
    expect(dashboardState.dataSources).toEqual([updatedDataSource])
    expect(dashboardState.data[dataSourceId]).toEqual({
      result: 'updated',
      _loaded: true,
    })

    collectionDispatchRequest.resolve({ data: { result: 'stale' } })
    await collectionPromise

    expect(dashboardState.data[dataSourceId]).toEqual({
      result: 'updated',
      _loaded: true,
    })
  })

  test('keeps a realtime update authoritative over a pending local update', async () => {
    const dashboardState = createDashboardState()
    const dataSourceId = 7
    const localUpdateRequest = deferred()
    const realtimeDataSource = { id: dataSourceId, name: 'Remote update' }
    dashboardState.dataSources = [{ id: dataSourceId, name: 'Initial' }]
    dashboardState.data = { [dataSourceId]: { result: 'initial' } }
    const update = vi.fn().mockReturnValue(localUpdateRequest.promise)
    const dispatchDataSource = vi
      .fn()
      .mockResolvedValue({ data: { result: 'remote' } })
    DataSourceService.mockReturnValue({ update, dispatch: dispatchDataSource })
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn((action, payload) => {
      if (action === 'dispatchDataSource') {
        return actions.dispatchDataSource.call(
          {
            $client: {},
            $registry: providerRegistry,
          },
          { state: dashboardState, commit },
          payload
        )
      }
      return Promise.resolve()
    })

    const localUpdate = actions.updateDataSource.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      { dataSourceId, values: { name: 'Local update' } }
    )
    await vi.waitFor(() => expect(update).toHaveBeenCalledOnce())

    await actions.handleDataSourceUpdated(
      { state: dashboardState, commit, dispatch },
      realtimeDataSource
    )
    localUpdateRequest.resolve({
      data: { id: dataSourceId, name: 'Stale local update' },
    })
    await localUpdate

    expect(dashboardState.dataSources).toEqual([realtimeDataSource])
    expect(dashboardState.data[dataSourceId]).toEqual({
      result: 'remote',
      _loaded: true,
    })
    expect(dispatchDataSource).toHaveBeenCalledOnce()
  })

  test('does not restore stale cache when a pending local update fails after realtime', async () => {
    const dashboardState = createDashboardState()
    const dataSourceId = 7
    const localUpdateRequest = deferred()
    const updateError = new Error('Stale local failure')
    const realtimeDataSource = { id: dataSourceId, name: 'Remote update' }
    dashboardState.dataSources = [{ id: dataSourceId, name: 'Initial' }]
    dashboardState.data = { [dataSourceId]: { result: 'initial' } }
    DataSourceService.mockReturnValue({
      update: vi.fn().mockReturnValue(localUpdateRequest.promise),
      dispatch: vi.fn().mockResolvedValue({ data: { result: 'remote' } }),
    })
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn((action, payload) => {
      if (action === 'dispatchDataSource') {
        return actions.dispatchDataSource.call(
          {
            $client: {},
            $registry: providerRegistry,
          },
          { state: dashboardState, commit },
          payload
        )
      }
      return Promise.resolve()
    })

    const localUpdate = actions.updateDataSource.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      { dataSourceId, values: { name: 'Local update' } }
    )
    await actions.handleDataSourceUpdated(
      { state: dashboardState, commit, dispatch },
      realtimeDataSource
    )
    localUpdate.catch(() => {})
    localUpdateRequest.reject(updateError)

    await expect(localUpdate).rejects.toBe(updateError)
    expect(dashboardState.dataSources).toEqual([realtimeDataSource])
    expect(dashboardState.data[dataSourceId]).toEqual({
      result: 'remote',
      _loaded: true,
    })
  })

  test.each([10, 20])(
    'reloads reset filter links only when the source table changes to %i',
    async (tableId) => {
      const dashboardState = createDashboardState()
      dashboardState.dataSources = [{ id: 7, table_id: 10 }]
      DataSourceService.mockReturnValue({
        update: vi
          .fn()
          .mockResolvedValue({ data: { id: 7, table_id: tableId } }),
      })
      const dispatch = vi.fn()

      await actions.updateDataSource.call(
        { $client: {}, $registry: providerRegistry },
        {
          state: dashboardState,
          commit: applyCommit(dashboardState),
          dispatch,
        },
        { dataSourceId: 7, values: { table_id: tableId } }
      )

      if (tableId === 10) {
        expect(dispatch).not.toHaveBeenCalledWith('fetchWidgets', 42)
      } else {
        expect(dispatch).toHaveBeenNthCalledWith(1, 'fetchWidgets', 42)
      }
    }
  )

  test('restores cached data when updating a data source fails', async () => {
    const dashboardState = createDashboardState()
    const dataSourceId = 7
    const previousData = { result: 'previous' }
    const updateError = new Error('Update failed')
    dashboardState.dataSources = [{ id: dataSourceId }]
    dashboardState.data = { [dataSourceId]: previousData }
    DataSourceService.mockReturnValue({
      update: vi.fn().mockRejectedValue(updateError),
    })
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn()

    await expect(
      actions.updateDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit, dispatch },
        { dataSourceId, values: { name: 'Invalid update' } }
      )
    ).rejects.toBe(updateError)

    expect(dashboardState.data[dataSourceId]).toEqual(previousData)
    expect(dispatch).not.toHaveBeenCalled()
  })

  test('uses a non-loading error state when a data source update fails without cached data', async () => {
    const dashboardState = createDashboardState()
    const dataSourceId = 7
    const updateError = new Error('Update failed')
    dashboardState.dataSources = [{ id: dataSourceId }]
    DataSourceService.mockReturnValue({
      update: vi.fn().mockRejectedValue(updateError),
    })
    const commit = applyCommit(dashboardState)

    await expect(
      actions.updateDataSource.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit, dispatch: vi.fn() },
        { dataSourceId, values: { name: 'Invalid update' } }
      )
    ).rejects.toBe(updateError)

    expect(dashboardState.data[dataSourceId]).toEqual({ _error: true })
  })

  test('does not add a temporary widget while its server layout is being created', async () => {
    const dashboardState = createDashboardState()
    let resolveCreateWidget
    const create = vi.fn(
      () =>
        new Promise((resolve) => {
          resolveCreateWidget = resolve
        })
    )
    WidgetService.mockReturnValue({ create })

    const dashboard = { id: 42 }
    const widget = { title: 'Summary', type: 'summary' }
    const createdWidget = {
      id: 1,
      dashboard_id: dashboard.id,
      ...widget,
      grid_x: 2,
      grid_y: 0,
      grid_width: 2,
      grid_height: 4,
    }
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn()
    dispatch.mockImplementation((action, payload) => {
      if (action === 'handleNewWidgetCreated') {
        return actions.handleNewWidgetCreated(
          { state: dashboardState, commit, dispatch },
          payload
        )
      }
      return Promise.resolve()
    })

    const createWidgetPromise = actions.createWidget.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      { dashboard, widget }
    )

    expect(commit).not.toHaveBeenCalled()

    resolveCreateWidget({ data: createdWidget })
    await createWidgetPromise

    expect(dispatch).toHaveBeenCalledWith(
      'handleNewWidgetCreated',
      createdWidget
    )
    expect(dashboardState.widgets).toEqual([createdWidget])
  })

  test('retries rejected secondary refreshes once after creating a widget', async () => {
    const dashboardState = createDashboardState()
    const dashboard = { id: 42 }
    const createdWidget = {
      id: 1,
      dashboard_id: dashboard.id,
      title: 'Summary',
      type: 'summary',
    }
    const create = vi.fn().mockResolvedValue({ data: createdWidget })
    WidgetService.mockReturnValue({ create })
    const commit = applyCommit(dashboardState)
    let dataSourceRefreshes = 0
    const dispatch = vi.fn((action, payload) => {
      if (action === 'handleNewWidgetCreated') {
        return actions.handleNewWidgetCreated(
          { state: dashboardState, commit, dispatch },
          payload
        )
      }
      if (action === 'fetchNewDataSources') {
        dataSourceRefreshes += 1
        return dataSourceRefreshes === 1
          ? Promise.reject(new Error('Refresh failed'))
          : Promise.resolve()
      }
      return Promise.resolve()
    })

    await expect(
      actions.createWidget.call(
        {
          $client: {},
          $registry: providerRegistry,
        },
        { state: dashboardState, commit, dispatch },
        {
          dashboard,
          widget: { title: 'Summary', type: 'summary' },
        }
      )
    ).resolves.toEqual(createdWidget)

    expect(dashboardState.widgets).toEqual([createdWidget])
    expect(dataSourceRefreshes).toBe(2)
    expect(dispatch).toHaveBeenCalledWith(
      'application/refreshPermissions',
      dashboard,
      { root: true }
    )
  })

  test('refetches filtered widgets and data sources after a layout invalidation', async () => {
    const dashboardState = createDashboardState()
    const dispatch = vi.fn().mockRejectedValue(new Error('Refresh failed'))
    const commit = applyCommit(dashboardState)

    await expect(
      actions.handleWidgetsLayoutUpdated({
        state: dashboardState,
        commit,
        dispatch,
      })
    ).resolves.toBeUndefined()

    expect(dispatch).toHaveBeenCalledWith('fetchWidgets', 42)
    expect(dispatch).toHaveBeenCalledWith('fetchNewDataSources', 42)
  })

  test('refetches canonical widgets for an update received during initial loading', async () => {
    const dashboardState = createDashboardState()
    dashboardState.loading = true
    const commit = applyCommit(dashboardState)
    const dispatch = vi.fn().mockResolvedValue()

    await actions.handleWidgetUpdated(
      { state: dashboardState, commit, dispatch },
      { id: 1, title: 'Updated while loading' }
    )

    expect(dispatch).toHaveBeenCalledWith('fetchWidgets', 42)
    expect(dashboardState.widgets).toEqual([])
  })

  test('upserts a data source update that arrives before its initial fetch', () => {
    const dashboardState = createDashboardState()

    mutations.UPDATE_DATA_SOURCE(dashboardState, {
      dataSourceId: 7,
      values: { id: 7, name: 'Realtime source' },
    })

    expect(dashboardState.dataSources).toEqual([
      { id: 7, name: 'Realtime source' },
    ])
  })

  test('does not add a created widget after navigating away', async () => {
    const dashboardState = createDashboardState()
    const createRequest = deferred()
    WidgetService.mockReturnValue({
      create: vi.fn().mockReturnValue(createRequest.promise),
    })
    const dispatch = vi.fn().mockResolvedValue()
    const dashboard = { id: 42 }

    const createPromise = actions.createWidget.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, dispatch },
      {
        dashboard,
        widget: { title: 'Summary', type: 'summary' },
      }
    )
    mutations.RESET(dashboardState)
    mutations.SET_DASHBOARD_ID(dashboardState, 99)
    const createdWidget = { id: 1, dashboard_id: 42, type: 'summary' }
    createRequest.resolve({ data: createdWidget })

    await expect(createPromise).resolves.toEqual(createdWidget)
    expect(dispatch).not.toHaveBeenCalled()
  })

  test('does not add a partial widget update for an unknown widget', () => {
    const state = {
      widgets: [{ id: 1, title: 'Existing widget' }],
    }

    mutations.UPDATE_WIDGET(state, {
      widgetId: 2,
      values: { title: 'Partial widget update' },
    })

    expect(state.widgets).toEqual([{ id: 1, title: 'Existing widget' }])
  })

  test('getWidgets returns the widgets in grid order without mutating the state', () => {
    const widgets = [
      { id: 3, grid_x: 0, grid_y: 4 },
      { id: 2, grid_x: 3, grid_y: 0 },
      { id: 1, grid_x: 0, grid_y: 0 },
    ]
    const state = { ...createState(), widgets }

    expect(getters.getWidgets(state).map((widget) => widget.id)).toEqual([
      1, 2, 3,
    ])
    expect(state.widgets.map((widget) => widget.id)).toEqual([3, 2, 1])
  })
})

describe('Dashboard application store public mode', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  const openPublicDashboard = (dashboardState, values = {}) => {
    const commit = applyCommit(dashboardState)
    actions.openPublicDashboard(
      { state: dashboardState, commit },
      {
        slug: 'public-slug',
        authToken: 'public-token',
        dashboardId: 42,
        widgets: [],
        dataSources: [],
        ...values,
      }
    )
    return commit
  }

  test('openPublicDashboard stores the public payload without fetching', () => {
    const dashboardState = createState()
    const widgets = [{ id: 1, data_source_id: 7, grid_x: 0, grid_y: 0 }]
    const dataSources = [{ id: 7, type: 'local_baserow_aggregate_rows' }]

    openPublicDashboard(dashboardState, { widgets, dataSources })

    expect(dashboardState.dashboardId).toBe(42)
    expect(dashboardState.widgets).toEqual(widgets)
    expect(dashboardState.dataSources).toEqual(dataSources)
    expect(dashboardState.loading).toBe(false)
    expect(getters.isPublic(dashboardState)).toBe(true)
    expect(getters.getPublicSlug(dashboardState)).toBe('public-slug')
    expect(getters.getPublicAuthToken(dashboardState)).toBe('public-token')
    expect(WidgetService).not.toHaveBeenCalled()
    expect(DataSourceService).not.toHaveBeenCalled()
  })

  test('dispatchDataSources dispatches the data sources of the top widgets first', async () => {
    const dashboardState = createState()
    openPublicDashboard(dashboardState, {
      widgets: [
        { id: 1, data_source_id: 8, grid_x: 0, grid_y: 4 },
        { id: 2, data_source_id: 7, grid_x: 0, grid_y: 0 },
      ],
      dataSources: [{ id: 7 }, { id: 8 }, { id: 9 }],
    })
    const dispatch = vi.fn().mockResolvedValue()

    await actions.dispatchDataSources({ state: dashboardState, dispatch })

    expect(
      dispatch.mock.calls.map(([action, payload]) => [
        action,
        payload.dataSourceId,
        payload.priority,
      ])
    ).toEqual([
      ['dispatchDataSource', 7, 0],
      ['dispatchDataSource', 8, 1],
      ['dispatchDataSource', 9, 2],
    ])
    expect(dispatch).toHaveBeenCalledWith(
      'dispatchDataSource',
      expect.objectContaining({ dashboardId: 42 })
    )
  })

  test.each([
    ['America/New_York', 'America/New_York'],
    ['Etc/Unknown', 'UTC'],
  ])(
    'dispatches public data with browser timezone %s',
    async (reported, expected) => {
      const dashboardState = createState()
      const commit = openPublicDashboard(dashboardState, {
        dataSources: [{ id: 7 }],
      })
      const publicDispatch = vi
        .fn()
        .mockResolvedValue({ data: { result: '60' } })
      PublicDashboardService.mockReturnValue({ dispatch: publicDispatch })
      const privateDispatch = vi.fn()
      DataSourceService.mockReturnValue({ dispatch: privateDispatch })

      await vi
        .spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions')
        .withImplementation(
          () => ({ timeZone: reported }),
          async () =>
            actions.dispatchDataSource.call(
              {
                $client: {},
                $registry: providerRegistry,
              },
              { state: dashboardState, commit },
              { dataSourceId: 7 }
            )
        )

      expect(publicDispatch).toHaveBeenCalledWith(
        'public-slug',
        7,
        'public-token',
        {
          widget_data: {},
          timezone: expected,
        }
      )
      expect(privateDispatch).not.toHaveBeenCalled()
      expect(dashboardState.data).toEqual({
        7: { result: '60', _loaded: true },
      })
    }
  )

  test('fetchInitial leaves the public mode', async () => {
    const dashboardState = createState()
    const commit = openPublicDashboard(dashboardState)
    const dispatch = vi.fn().mockResolvedValue([])

    await actions.fetchInitial.call(
      {
        $client: {},
        $registry: providerRegistry,
      },
      { state: dashboardState, commit, dispatch },
      { dashboardId: 43, forEditing: false }
    )

    expect(getters.isPublic(dashboardState)).toBe(false)
    expect(getters.getPublicAuthToken(dashboardState)).toBe(null)
    expect(dashboardState.dashboardId).toBe(43)
  })

  test('setPublicAuthToken remembers the token in a cookie keyed by the slug', async () => {
    const dashboardState = createState()
    const commit = applyCommit(dashboardState)
    const app = { name: 'nuxt app' }

    await actions.setPublicAuthToken.call(
      { app },
      { commit },
      { slug: 'public-slug', token: 'public-token' }
    )

    expect(setToken).toHaveBeenCalledWith(app, 'public-token', 'public-slug')
    expect(getters.getPublicSlug(dashboardState)).toBe('public-slug')
    expect(getters.getPublicAuthToken(dashboardState)).toBe('public-token')
  })

  test('restorePublicAuthToken returns the token that was just entered', async () => {
    const dashboardState = createState()
    openPublicDashboard(dashboardState)

    const token = await actions.restorePublicAuthToken.call(
      { app: {} },
      { state: dashboardState },
      { slug: 'public-slug' }
    )

    expect(token).toBe('public-token')
    expect(getToken).not.toHaveBeenCalled()
  })

  test('restorePublicAuthToken reads the cookie of another slug', async () => {
    const dashboardState = createState()
    openPublicDashboard(dashboardState)
    const app = { name: 'nuxt app' }
    getToken.mockResolvedValue('cookie-token')

    const token = await actions.restorePublicAuthToken.call(
      { app },
      { state: dashboardState },
      { slug: 'other-slug' }
    )

    expect(token).toBe('cookie-token')
    expect(getToken).toHaveBeenCalledWith(app, 'other-slug')
  })

  test('restorePublicAuthToken returns null without a cookie', async () => {
    const dashboardState = createState()
    getToken.mockResolvedValue(undefined)

    const token = await actions.restorePublicAuthToken.call(
      { app: {} },
      { state: dashboardState },
      { slug: 'public-slug' }
    )

    expect(token).toBe(null)
  })
})

describe('Dashboard application store without live data', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  test('a template preview shows its widgets without running their data sources', async () => {
    const widget = {
      id: 1,
      type: 'summary',
      title: 'Open tasks',
      description: '',
      data_source_id: 7,
      grid_x: 0,
      grid_y: 0,
      grid_width: 2,
      grid_height: 2,
    }
    const dataSource = {
      id: 7,
      type: 'local_baserow_aggregate_rows',
      aggregation_type: 'sum',
      context_data: { field: { id: 3, type: 'number' } },
    }
    const dispatch = vi.fn()
    WidgetService.mockReturnValue({
      getAllWidgets: vi.fn().mockResolvedValue({ data: [widget] }),
    })
    DataSourceService.mockReturnValue({
      getAllDataSources: vi.fn().mockResolvedValue({ data: [dataSource] }),
      dispatch,
    })
    PublicDashboardService.mockReturnValue({ dispatch })

    const template = await mountSuspended(DashboardTemplate, {
      props: { pageValue: { dashboard: { id: 42 } } },
      global: {
        provide: { withoutLiveData: true },
        stubs: { Dashboard: true },
      },
    })
    await flushPromises()
    const wrapper = await mountSuspended(DashboardWidget, {
      props: {
        dashboard: { id: 42, workspace: { id: 1 } },
        widget,
        storePrefix: 'template/',
      },
      global: { stubs: { WidgetContextMenu: true } },
    })
    await flushPromises()

    expect(dispatch).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Open tasks')
    expect(wrapper.classes()).not.toContain('skeleton-loading')
    expect(
      wrapper.find('.dashboard-widget__configuration-status').exists()
    ).toBe(false)
    expect(wrapper.find('.dashboard-summary-widget__summary').text()).toBe('')
    wrapper.unmount()
    template.unmount()
  })
})
