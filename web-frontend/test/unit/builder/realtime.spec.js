import { registerRealtimeEvents } from '@baserow/modules/builder/realtime'
import { TestApp } from '@baserow/test/helpers/testApp'

// Capture the handlers registered by registerRealtimeEvents so we can invoke
// individual realtime events directly.
const getHandlers = () => {
  const handlers = {}
  registerRealtimeEvents({
    registerEvent: (name, fn) => {
      handlers[name] = fn
    },
  })
  return handlers
}

const builder = { id: 1 }

// selectedPage is the page the client is currently viewing; sharedPage always
// exists in the store. getPageContext resolves page ids against these two.
const buildStore = ({ selectedPage, sharedPage }) => ({
  getters: {
    'page/getSelected': selectedPage,
    'application/get': () => builder,
    'page/getSharedPage': () => sharedPage,
  },
  dispatch: vi.fn(),
})

const dispatchedWith = (store, action) =>
  store.dispatch.mock.calls
    .filter(([name]) => name === action)
    .map(([, p]) => p)

describe('builder realtime element_moved', () => {
  const regularPage = { id: 10, builder_id: builder.id }
  const sharedPage = { id: 99, builder_id: builder.id }

  test('same-page move only updates the graph', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    handlers.element_moved(
      { store },
      { page_id: regularPage.id, graph: { 0: 1 } }
    )

    expect(dispatchedWith(store, 'page/forceUpdate')).toEqual([
      { page: regularPage, values: { graph: { 0: 1 } } },
    ])
    expect(dispatchedWith(store, 'element/refreshCachedValues')).toEqual([
      { page: regularPage },
    ])
    // No relocation for a same-page move.
    expect(dispatchedWith(store, 'element/forceDelete')).toEqual([])
    expect(dispatchedWith(store, 'element/forceCreate')).toEqual([])
  })

  test('cross-page move (viewing the source page) relocates the element', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    const element = { id: 5, page_id: sharedPage.id, type: 'heading' }
    handlers.element_moved(
      { store },
      {
        source_page_id: regularPage.id,
        source_graph: { source: true },
        page_id: sharedPage.id,
        graph: { target: true },
        elements: [element],
      }
    )

    // Removed from the source page, source graph refreshed.
    expect(dispatchedWith(store, 'element/forceDelete')).toEqual([
      { builder, page: regularPage, elementId: 5 },
    ])
    // Added to the target page, both graphs applied.
    expect(dispatchedWith(store, 'element/forceCreate')).toEqual([
      { page: sharedPage, element },
    ])
    expect(dispatchedWith(store, 'page/forceUpdate')).toEqual([
      { page: regularPage, values: { graph: { source: true } } },
      { page: sharedPage, values: { graph: { target: true } } },
    ])
  })

  test('cross-page move relocates the workflow actions too', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    const element = { id: 5, page_id: sharedPage.id, type: 'button' }
    const workflowAction = { id: 9, element_id: 5 }
    handlers.element_moved(
      { store },
      {
        source_page_id: regularPage.id,
        source_graph: { source: true },
        page_id: sharedPage.id,
        graph: { target: true },
        elements: [element],
        workflow_actions: [workflowAction],
      }
    )

    // Removed from the source page's workflow action store...
    expect(dispatchedWith(store, 'builderWorkflowAction/forceDelete')).toEqual([
      { page: regularPage, workflowActionId: 9 },
    ])
    // ...and re-created on the target page.
    expect(dispatchedWith(store, 'builderWorkflowAction/forceCreate')).toEqual([
      { page: sharedPage, workflowAction },
    ])
  })

  test('delete removes the records and applies the relinked graph', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    // Delete a container that had a sibling; the relinked graph keeps the sibling.
    handlers.element_deleted(
      { store },
      {
        element_id: 2,
        element_ids: [2],
        page_id: regularPage.id,
        graph: { relinked: true },
      }
    )

    expect(dispatchedWith(store, 'element/forceDelete')).toEqual([
      { builder, page: regularPage, elementId: 2 },
    ])
    expect(dispatchedWith(store, 'page/forceUpdate')).toEqual([
      { page: regularPage, values: { graph: { relinked: true } } },
    ])
  })

  test('delete removes a whole container subtree (all element_ids)', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    handlers.element_deleted(
      { store },
      {
        element_id: 2,
        element_ids: [2, 3, 4],
        page_id: regularPage.id,
        graph: { relinked: true },
      }
    )

    expect(dispatchedWith(store, 'element/forceDelete')).toEqual([
      { builder, page: regularPage, elementId: 2 },
      { builder, page: regularPage, elementId: 3 },
      { builder, page: regularPage, elementId: 4 },
    ])
  })

  test('cross-page move (viewing an unrelated page) still adds to the target', () => {
    const handlers = getHandlers()
    // The client is viewing a different page; the source page isn't loaded.
    const otherPage = { id: 20, builder_id: builder.id }
    const store = buildStore({ selectedPage: otherPage, sharedPage })

    const element = { id: 5, page_id: sharedPage.id, type: 'heading' }
    handlers.element_moved(
      { store },
      {
        source_page_id: regularPage.id,
        source_graph: { source: true },
        page_id: sharedPage.id,
        graph: { target: true },
        elements: [element],
      }
    )

    // Source page not loaded: nothing removed.
    expect(dispatchedWith(store, 'element/forceDelete')).toEqual([])
    // Target (shared) page still receives the element.
    expect(dispatchedWith(store, 'element/forceCreate')).toEqual([
      { page: sharedPage, element },
    ])
    expect(dispatchedWith(store, 'page/forceUpdate')).toEqual([
      { page: sharedPage, values: { graph: { target: true } } },
    ])
  })
})

describe('builder realtime workflow_actions_reordered', () => {
  const regularPage = { id: 10, builder_id: builder.id }
  const sharedPage = { id: 99, builder_id: builder.id }

  test('dispatches forceOrder for the reordered page', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    handlers.workflow_actions_reordered(
      { store },
      { page_id: regularPage.id, element_id: 5, order: [3, 1, 2] }
    )

    expect(dispatchedWith(store, 'builderWorkflowAction/forceOrder')).toEqual([
      { page: regularPage, order: [3, 1, 2], elementId: 5 },
    ])
  })

  test('is a no-op when the page is not loaded', () => {
    const handlers = getHandlers()
    const store = buildStore({ selectedPage: regularPage, sharedPage })

    handlers.workflow_actions_reordered(
      { store },
      { page_id: 12345, order: [3, 1, 2] }
    )

    expect(dispatchedWith(store, 'builderWorkflowAction/forceOrder')).toEqual(
      []
    )
  })
})

describe('builder realtime integration invalidation', () => {
  const application = { id: 1, type: 'builder', workspace: { id: 2 } }
  const buildAppStore = () => ({
    getters: {
      'application/get': (id) =>
        id === application.id ? application : undefined,
      'workspace/getAll': [],
      'application/getAllOfWorkspace': () => [application],
      'application/getSharedApplication': () => undefined,
      'integration/getIntegrations': () => [],
    },
    dispatch: vi.fn().mockResolvedValue([]),
  })
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  test.each([
    'integration_invalidated',
    'integration_created',
    'integration_updated',
    'integration_deleted',
  ])(
    '%s refetches an owned list before redispatching sources',
    async (event) => {
      const handlers = getHandlers()
      const store = buildAppStore()
      const completed = handlers[event](
        { store },
        { integration_id: 5, application_id: application.id }
      )
      expect(dispatchedWith(store, 'integration/invalidate')).toEqual([
        { application: { id: application.id } },
      ])
      expect(dispatchedWith(store, 'integration/fetch')).toEqual([])
      await vi.advanceTimersByTimeAsync(50)
      await completed
      expect(dispatchedWith(store, 'integration/fetch')).toEqual([
        { application },
      ])
      expect(
        dispatchedWith(store, 'dataSource/redispatchForIntegration')
      ).toEqual([{ builder: application, integrationId: 5 }])
    }
  )

  test('legacy configuration is ignored rather than merged', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    const completed = handlers.integration_updated(
      { store },
      {
        integration: {
          id: 5,
          application_id: application.id,
          name: 'Private canary',
          context_data: { secret: true },
        },
      }
    )
    await vi.advanceTimersByTimeAsync(50)
    await completed
    expect(
      store.dispatch.mock.calls.some(([, value]) =>
        JSON.stringify(value).includes('canary')
      )
    ).toBe(false)
    expect(dispatchedWith(store, 'integration/forceUpdate')).toEqual([])
    expect(dispatchedWith(store, 'integration/forceCreate')).toEqual([])
  })

  test('a burst of changes shares one list reload', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    const first = handlers.integration_invalidated(
      { store },
      { integration_id: 5, application_id: 1 }
    )
    const second = handlers.integration_invalidated(
      { store },
      { integration_id: 6, application_id: 1 }
    )
    await vi.advanceTimersByTimeAsync(50)
    await Promise.all([first, second])
    expect(dispatchedWith(store, 'integration/fetch')).toHaveLength(1)
    expect(
      dispatchedWith(store, 'dataSource/redispatchForIntegration').map(
        ({ integrationId }) => integrationId
      )
    ).toEqual([5, 6])
  })

  test('an event arriving during a reload gets a following reload', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    let release
    const pending = new Promise((resolve) => {
      release = resolve
    })
    let fetches = 0
    store.dispatch.mockImplementation((action) => {
      if (action === 'integration/fetch' && ++fetches === 1) return pending
      return Promise.resolve([])
    })
    const first = handlers.integration_invalidated(
      { store },
      { integration_id: 5, application_id: 1 }
    )
    await vi.advanceTimersByTimeAsync(50)
    const second = handlers.integration_invalidated(
      { store },
      { integration_id: 6, application_id: 1 }
    )
    expect(dispatchedWith(store, 'integration/fetch')).toHaveLength(1)
    release([])
    await first
    await vi.advanceTimersByTimeAsync(50)
    await second
    expect(dispatchedWith(store, 'integration/fetch')).toHaveLength(2)
    expect(
      dispatchedWith(store, 'dataSource/redispatchForIntegration').map(
        ({ integrationId }) => integrationId
      )
    ).toEqual([5, 6])
  })

  test('queues do not combine different stores', async () => {
    const handlers = getHandlers()
    const firstStore = buildAppStore()
    const secondStore = buildAppStore()
    const first = handlers.integration_invalidated(
      { store: firstStore },
      { integration_id: 5, application_id: 1 }
    )
    const second = handlers.integration_invalidated(
      { store: secondStore },
      { integration_id: 5, application_id: 1 }
    )
    await vi.advanceTimersByTimeAsync(50)
    await Promise.all([first, second])
    expect(dispatchedWith(firstStore, 'integration/fetch')).toHaveLength(1)
    expect(dispatchedWith(secondStore, 'integration/fetch')).toHaveLength(1)
  })

  test('unloaded applications are not reloaded', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    await handlers.integration_invalidated(
      { store },
      { integration_id: 5, application_id: 999 }
    )
    await vi.advanceTimersByTimeAsync(50)
    expect(dispatchedWith(store, 'integration/fetch')).toEqual([])
  })
})

describe('builder realtime identity events', () => {
  const matchingIntegration = {
    id: 5,
    type: 'local_baserow',
    authorized_subject: { id: 10, type: 'auth.User' },
  }
  const builder = {
    id: 1,
    type: 'builder',
    workspace: { id: 2 },
    integrations: [matchingIntegration],
  }

  const buildAppStore = ({ sharedApplication, selectedPage = null } = {}) => ({
    getters: {
      'application/get': (id) => (id === builder.id ? builder : undefined),
      'application/getSharedApplication': (workspace) =>
        workspace.id === sharedApplication?.workspace.id
          ? sharedApplication
          : undefined,
      'page/getSelected': selectedPage,
      'application/getAll': [
        builder,
        {
          id: 2,
          type: 'builder',
          workspace: { id: 3 },
          integrations: [matchingIntegration],
        },
        {
          id: 3,
          type: 'automation',
          workspace: { id: 2 },
          integrations: [matchingIntegration],
        },
        {
          id: 4,
          type: 'builder',
          workspace: { id: 2 },
          integrations: [
            {
              ...matchingIntegration,
              authorized_subject: { id: 11, type: 'auth.User' },
            },
          ],
        },
      ],
    },
    dispatch: vi.fn(),
  })

  test.each([
    ['identity_created', { workspace_id: 2, identity: { id: 10 } }],
    ['identity_deleted', { workspace_id: 2, identity_id: 10 }],
  ])(
    '%s re-dispatches data sources using the authorized identity',
    (event, data) => {
      const handlers = getHandlers()
      const store = buildAppStore()

      handlers[event]({ store }, data)

      expect(
        dispatchedWith(store, 'dataSource/redispatchForIntegration')
      ).toEqual([{ builder, integrationId: matchingIntegration.id }])
    }
  )

  test('a workspace integration authorized as the identity re-dispatches the open builder', () => {
    const handlers = getHandlers()
    const workspaceIntegration = { ...matchingIntegration, id: 6 }
    const store = buildAppStore({
      sharedApplication: {
        id: 99,
        type: 'shared',
        workspace: { id: 2 },
        integrations: [workspaceIntegration],
      },
      selectedPage: { id: 10, builder_id: builder.id },
    })

    handlers.identity_deleted({ store }, { workspace_id: 2, identity_id: 10 })

    expect(
      dispatchedWith(store, 'dataSource/redispatchForIntegration')
    ).toEqual([
      { builder, integrationId: matchingIntegration.id },
      { builder, integrationId: workspaceIntegration.id },
    ])
  })
})

describe('builder realtime shared integration invalidation', () => {
  const sharedApplication = { id: 99, type: 'shared', workspace: { id: 2 } }
  const builder = {
    id: 1,
    type: 'builder',
    workspace: { id: 2 },
    _workspaceIntegrationTypes: ['smtp'],
  }
  const otherBuilder = { id: 3, type: 'builder', workspace: { id: 4 } }
  const buildAppStore = ({
    selectedPage = { id: 10, builder_id: builder.id },
    consumers = [builder],
  } = {}) => ({
    getters: {
      'application/get': (id) =>
        [sharedApplication, builder, otherBuilder, ...consumers].find(
          (application) => application.id === id
        ),
      'page/getSelected': selectedPage,
      'workspace/getAll': [sharedApplication.workspace],
      'application/getSharedApplication': () => sharedApplication,
      'application/getAllOfWorkspace': () => consumers,
      'integration/getIntegrations': (application) =>
        application?.id === sharedApplication.id ? [{ id: 5 }] : [],
    },
    dispatch: vi.fn().mockResolvedValue([]),
  })
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  test.each(['created', 'updated', 'deleted'])(
    '%s uses a consumer endpoint for app-only viewers',
    async (changeType) => {
      const handlers = getHandlers()
      const store = buildAppStore()
      const completed = handlers.integration_invalidated(
        { store },
        {
          change_type: changeType,
          integration_id: 5,
          application_id: sharedApplication.id,
          workspace_id: 2,
        }
      )
      await vi.advanceTimersByTimeAsync(50)
      await completed
      expect(dispatchedWith(store, 'integration/fetch')).toEqual([])
      expect(
        dispatchedWith(store, 'integration/fetchWorkspaceIntegrations')
      ).toEqual([{ application: builder, force: true }])
      expect(
        dispatchedWith(store, 'dataSource/redispatchForIntegration')
      ).toEqual([{ builder, integrationId: 5 }])
    }
  )

  test('consumers offering the same types share a workspace reload', async () => {
    const handlers = getHandlers()
    const store = buildAppStore({ consumers: [builder, { ...builder, id: 7 }] })
    const completed = handlers.integration_invalidated(
      { store },
      { integration_id: 5, application_id: 99, workspace_id: 2 }
    )
    await vi.advanceTimersByTimeAsync(50)
    await completed
    expect(
      dispatchedWith(store, 'integration/fetchWorkspaceIntegrations')
    ).toHaveLength(1)
  })

  test('an unpermitted consumer does not hide a permitted one offering the same types', async () => {
    const handlers = getHandlers()
    const viewer = { ...builder, id: 7 }
    const store = buildAppStore({ consumers: [viewer, builder] })
    const app = {
      $hasPermission: vi.fn(
        (operation, application) =>
          operation === 'application.list_integrations' &&
          application.id === builder.id
      ),
    }
    const completed = handlers.integration_invalidated(
      { store, app },
      { integration_id: 5, application_id: 99, workspace_id: 2 }
    )
    await vi.advanceTimersByTimeAsync(50)
    await completed
    expect(
      dispatchedWith(store, 'integration/fetchWorkspaceIntegrations')
    ).toEqual([{ application: builder, force: true }])
    expect(app.$hasPermission).toHaveBeenCalledWith(
      'application.list_integrations',
      viewer,
      2
    )
  })

  test('a demotion to an unloaded application reloads the previous shared owner', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    const completed = handlers.integration_invalidated(
      { store },
      {
        integration_id: 5,
        application_id: 300,
        previous_application_id: 99,
        workspace_id: 2,
      }
    )
    await vi.advanceTimersByTimeAsync(50)
    await completed
    expect(dispatchedWith(store, 'integration/fetch')).toEqual([])
    expect(
      dispatchedWith(store, 'integration/fetchWorkspaceIntegrations')
    ).toEqual([{ application: builder, force: true }])
  })

  test('workspace settings viewers can reload the shared management list', async () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    const app = { $hasPermission: vi.fn().mockReturnValue(true) }
    const completed = handlers.integration_invalidated(
      { store, app },
      { integration_id: 5, application_id: 99, workspace_id: 2 }
    )
    await vi.advanceTimersByTimeAsync(50)
    await completed
    expect(dispatchedWith(store, 'integration/fetch')).toEqual([
      { application: sharedApplication },
    ])
    expect(
      dispatchedWith(store, 'integration/fetchWorkspaceIntegrations')
    ).toEqual([])
  })

  test.each([null, { id: 10, builder_id: otherBuilder.id }])(
    'does not redispatch an absent builder or one in another workspace',
    async (selectedPage) => {
      const handlers = getHandlers()
      const store = buildAppStore({ selectedPage })
      const completed = handlers.integration_invalidated(
        { store },
        { integration_id: 5, application_id: 99, workspace_id: 2 }
      )
      await vi.advanceTimersByTimeAsync(50)
      await completed
      expect(
        dispatchedWith(store, 'dataSource/redispatchForIntegration')
      ).toEqual([])
    }
  )
})

describe('builder realtime integration REST reloads', () => {
  const workspace = { id: 1 }
  const sharedApplication = {
    id: 99,
    type: 'shared',
    workspace,
    name: '__shared__',
    order: 0,
  }
  const database = (id) => ({
    id,
    name: `Database ${id}`,
    type: 'database',
    workspace,
    tables: [],
  })
  const integration = (id, applicationId, name) => ({
    id,
    application_id: applicationId,
    type: 'smtp',
    name,
    order: `${id}`,
    can_associate: true,
  })
  let testApp
  let store
  beforeEach(async () => {
    testApp = new TestApp()
    store = testApp.store
    await store.dispatch('workspace/forceCreate', {
      ...workspace,
      name: 'Acme',
    })
    await store.dispatch('application/forceCreate', sharedApplication)
    await store.dispatch('application/forceCreate', database(100))
    await store.dispatch('application/forceCreate', database(101))
    vi.useFakeTimers()
  })
  afterEach(async () => {
    vi.useRealTimers()
    await testApp.afterEach()
  })
  const get = (id) => store.getters['application/get'](id)
  const items = (id) => store.getters['integration/getIntegrations'](get(id))
  const add = (applicationId, value) =>
    store.dispatch('integration/forceCreate', {
      application: get(applicationId),
      integration: value,
    })
  const workspaceReply = (values) =>
    testApp.mock.onGet('application/100/workspace-integrations/').reply(200, {
      shared_application: sharedApplication,
      integration_types: ['smtp'],
      integrations: values,
    })
  const invalidate = async (data) => {
    const done = getHandlers().integration_invalidated({ store }, data)
    await vi.advanceTimersByTimeAsync(50)
    await done
  }

  test('a promotion reloads both owners and uses REST ordering', async () => {
    await add(100, integration(5, 100, 'Old name'))
    await add(99, integration(1, 99, 'Team'))
    testApp.mock.onGet('application/100/integrations/').reply(200, [])
    workspaceReply([
      integration(1, 99, 'Team'),
      integration(5, 99, 'Shared name'),
    ])
    await invalidate({
      integration_id: 5,
      application_id: 99,
      previous_application_id: 100,
      workspace_id: 1,
    })
    expect(items(100)).toEqual([])
    expect(items(99).map(({ name }) => name)).toEqual(['Team', 'Shared name'])
    expect(
      store.getters['integration/getUsableIntegrations'](get(101)).map(
        ({ name }) => name
      )
    ).toEqual(['Team', 'Shared name'])
  })

  test('a demotion to an unloaded owner removes the old shared reference', async () => {
    await add(99, integration(5, 99, 'Old name'))
    workspaceReply([])
    await invalidate({
      integration_id: 5,
      application_id: 300,
      previous_application_id: 99,
      workspace_id: 1,
    })
    expect(items(99)).toEqual([])
    expect(
      testApp.mock.history.get.some(({ url }) => url.includes('/300/'))
    ).toBe(false)
  })

  test('a restricted REST response updates eligibility while preserving cached editor state', async () => {
    await add(99, {
      ...integration(5, 99, 'Private canary'),
      context_data: { secret: true },
    })
    const retained = items(99)[0]
    workspaceReply([{ id: 5, can_associate: false }])
    await invalidate({ integration_id: 5, application_id: 99, workspace_id: 1 })
    expect(items(99)[0]).toBe(retained)
    expect(retained.can_associate).toBe(false)
    expect(retained.name).toBe('Private canary')
  })

  test('deletion removes an owned integration after refreshing its list', async () => {
    await add(100, integration(5, 100, 'Deleted'))
    testApp.mock.onGet('application/100/integrations/').reply(200, [])
    await invalidate({
      change_type: 'deleted',
      integration_id: 5,
      application_id: 100,
      workspace_id: 1,
    })
    expect(items(100)).toEqual([])
  })
})

describe('builder realtime user source events', () => {
  const application = { id: 1 }

  const buildAppStore = ({ userSource = null } = {}) => ({
    getters: {
      'application/get': (id) =>
        id === application.id ? application : undefined,
      'userSource/getUserSourceById': () => userSource,
    },
    dispatch: vi.fn(),
  })

  test('user_source_created dispatches forceCreate', () => {
    const handlers = getHandlers()
    const store = buildAppStore()
    const userSource = { id: 7, application_id: application.id }

    handlers.user_source_created(
      { store },
      { user_source: userSource, before_id: 2 }
    )

    expect(dispatchedWith(store, 'userSource/forceCreate')).toEqual([
      { application, userSource, beforeId: 2 },
    ])
  })

  test('user_source_updated dispatches forceUpdate for a known user source', () => {
    const handlers = getHandlers()
    const existing = { id: 7, application_id: application.id, name: 'Old' }
    const store = buildAppStore({ userSource: existing })
    const values = { id: 7, application_id: application.id, name: 'New' }

    handlers.user_source_updated({ store }, { user_source: values })

    expect(dispatchedWith(store, 'userSource/forceUpdate')).toEqual([
      { application, userSource: existing, values },
    ])
  })

  test('user_source_deleted dispatches forceDelete', () => {
    const handlers = getHandlers()
    const store = buildAppStore()

    handlers.user_source_deleted(
      { store },
      { user_source_id: 7, application_id: application.id }
    )

    expect(dispatchedWith(store, 'userSource/forceDelete')).toEqual([
      { application, userSourceId: 7 },
    ])
  })
})

describe('builder realtime data_source_updated relocation', () => {
  const builderApp = { id: 1 }
  const contentPage = { id: 10, builder_id: builderApp.id }
  const sharedPage = { id: 99, builder_id: builderApp.id }

  const elementsByPage = {
    [contentPage.id]: [{ id: 1, page_id: contentPage.id }],
    [sharedPage.id]: [{ id: 2, page_id: sharedPage.id }],
  }

  const buildStore = (dataSource) => ({
    getters: {
      'page/getSelected': contentPage,
      'application/get': () => builderApp,
      'page/getSharedPage': () => sharedPage,
      'dataSource/getPagesDataSourceById': () => dataSource,
      'element/getElementsOrdered': (page) => elementsByPage[page.id],
    },
    dispatch: vi.fn(),
  })

  test('relocates the data source when its page changed (un-share via undo)', () => {
    const handlers = getHandlers()
    // The data source currently lives on the shared page in the store...
    const dataSource = { id: 5, page_id: sharedPage.id }
    const store = buildStore(dataSource)

    // ...but the event says it now belongs to the content page.
    handlers.data_source_updated(
      { store },
      { data_source: { id: 5, page_id: contentPage.id, name: 'DS' } }
    )

    expect(dispatchedWith(store, 'dataSource/forcePageMove')).toEqual([
      { pageSource: sharedPage, pageDest: contentPage, dataSourceId: 5 },
    ])
    expect(dispatchedWith(store, 'dataSource/forceUpdate')).toEqual([
      {
        page: contentPage,
        dataSource,
        values: { id: 5, page_id: contentPage.id, name: 'DS' },
      },
    ])
  })

  test('does not relocate when the page is unchanged', () => {
    const handlers = getHandlers()
    const dataSource = { id: 5, page_id: contentPage.id }
    const store = buildStore(dataSource)

    handlers.data_source_updated(
      { store },
      { data_source: { id: 5, page_id: contentPage.id, name: 'DS' } }
    )

    expect(dispatchedWith(store, 'dataSource/forcePageMove')).toEqual([])
    expect(dispatchedWith(store, 'dataSource/forceUpdate')).toEqual([
      {
        page: contentPage,
        dataSource,
        values: { id: 5, page_id: contentPage.id, name: 'DS' },
      },
    ])
  })

  test('re-dispatches the collection elements of the updated data source', () => {
    const handlers = getHandlers()
    const dataSource = { id: 5, page_id: contentPage.id }
    const store = buildStore(dataSource)

    handlers.data_source_updated(
      { store },
      { data_source: { id: 5, page_id: contentPage.id, filters: [] } }
    )

    expect(dispatchedWith(store, 'element/emitElementEvent')).toEqual([
      {
        event: 'DATA_SOURCE_AFTER_UPDATE',
        elements: [
          ...elementsByPage[contentPage.id],
          ...elementsByPage[sharedPage.id],
        ],
        dataSourceId: 5,
        builder: builderApp,
      },
    ])
  })
})
