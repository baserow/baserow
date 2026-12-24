import { TestApp } from '@baserow/test/helpers/testApp'
import nodeStore from '@baserow/modules/automation/store/automationWorkflowNode'

const ROUTER_EDGES = [{ uid: 'edge-1', label: 'Branch', condition: '' }]

describe('automationWorkflowNode updateDebounced', () => {
  let testApp = null
  let store = null
  let workflow = null
  let httpNode = null
  let routerNode = null

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
    if (!store.hasModule('testNodes')) {
      store.registerModule('testNodes', nodeStore)
    }
    workflow = { id: 7, nodes: [], selectedNodeId: null }
    store.commit('testNodes/SET_ITEMS', {
      workflow,
      nodes: [
        {
          id: 1,
          type: 'http_request',
          label: '',
          workflow: 7,
          service: { id: 11, url: 'https://old.example.com' },
        },
        {
          id: 2,
          type: 'router',
          label: '',
          workflow: 7,
          service: { id: 12, edges: ROUTER_EDGES },
        },
      ],
    })
    httpNode = store.getters['testNodes/findById'](workflow, 1)
    routerNode = store.getters['testNodes/findById'](workflow, 2)
    testApp.mock
      .onPatch('automation/node/1/')
      .reply(({ data }) => [200, { id: 1, ...httpNode, ...JSON.parse(data) }])
    testApp.mock
      .onPatch('automation/node/2/')
      .reply(({ data }) => [200, { id: 2, ...routerNode, ...JSON.parse(data) }])
    vi.useFakeTimers()
  })

  afterEach(async () => {
    // Send anything still waiting, so no change carries over to the next test.
    await vi.runAllTimersAsync()
    vi.useRealTimers()
    await testApp.afterEach()
  })

  test('changes made to one node are never applied to or sent for another', async () => {
    const httpService = { ...httpNode.service, url: 'https://new.example.com' }
    const httpUpdate = store.dispatch('testNodes/updateDebounced', {
      workflow,
      node: httpNode,
      values: { service: httpService },
    })
    // Another node changes while the first one's change is still waiting.
    const routerUpdate = store.dispatch('testNodes/updateDebounced', {
      workflow,
      node: routerNode,
      values: { label: 'Router' },
    })
    await vi.advanceTimersByTimeAsync(0)

    expect(routerNode.service).toEqual({ id: 12, edges: ROUTER_EDGES })
    expect(routerNode.label).toBe('Router')
    expect(httpNode.service.url).toBe('https://new.example.com')

    await vi.advanceTimersByTimeAsync(500)
    await Promise.all([httpUpdate, routerUpdate])

    const patches = Object.fromEntries(
      testApp.mock.history.patch.map((request) => [
        request.url,
        JSON.parse(request.data),
      ])
    )
    expect(patches).toEqual({
      'automation/node/1/': { service: httpService },
      'automation/node/2/': { label: 'Router' },
    })
    expect(routerNode.service.edges).toEqual(ROUTER_EDGES)
    expect(httpNode.service.url).toBe('https://new.example.com')
  })

  test('batches the changes made to the same node into one request', async () => {
    const first = store.dispatch('testNodes/updateDebounced', {
      workflow,
      node: httpNode,
      values: { label: 'Fetch' },
    })
    const service = { ...httpNode.service, url: 'https://new.example.com' }
    const second = store.dispatch('testNodes/updateDebounced', {
      workflow,
      node: httpNode,
      values: { service },
    })

    await vi.advanceTimersByTimeAsync(500)
    await Promise.all([first, second])

    expect(testApp.mock.history.patch).toHaveLength(1)
    expect(JSON.parse(testApp.mock.history.patch[0].data)).toEqual({
      label: 'Fetch',
      service,
    })
  })
})
