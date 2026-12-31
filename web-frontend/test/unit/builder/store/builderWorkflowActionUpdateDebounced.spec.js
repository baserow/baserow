import { TestApp } from '@baserow/test/helpers/testApp'
import workflowActionStore from '@baserow/modules/builder/store/builderWorkflowAction'

describe('builderWorkflowAction updateDebounced', () => {
  let testApp = null
  let store = null
  let page = null
  let notification = null
  let openPage = null

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
    if (!store.hasModule('testWorkflowActions')) {
      store.registerModule('testWorkflowActions', workflowActionStore)
    }
    page = { id: 5, workflowActions: [] }
    store.commit('testWorkflowActions/SET_ITEMS', {
      page,
      workflowActions: [
        {
          id: 1,
          type: 'notification',
          element_id: 10,
          event: 'click',
          order: 1,
          title: 'Old title',
          description: '',
        },
        {
          id: 2,
          type: 'open_page',
          element_id: 20,
          event: 'click',
          order: 1,
          navigate_to_url: 'https://old.example.com',
        },
      ],
    })
    ;[notification, openPage] = page.workflowActions
    testApp.mock
      .onPatch('builder/workflow_action/1/')
      .reply(({ data }) => [200, { ...notification, ...JSON.parse(data) }])
    testApp.mock
      .onPatch('builder/workflow_action/2/')
      .reply(({ data }) => [200, { ...openPage, ...JSON.parse(data) }])
    vi.useFakeTimers()
  })

  afterEach(async () => {
    // Send anything still waiting, so no change carries over to the next test.
    await vi.runAllTimersAsync()
    vi.useRealTimers()
    await testApp.afterEach()
  })

  test('changes made to one action are never applied to or sent for another', async () => {
    const notificationUpdate = store.dispatch(
      'testWorkflowActions/updateDebounced',
      { page, workflowAction: notification, values: { title: 'New title' } }
    )
    // Another action changes while the first one's change is still waiting.
    const openPageUpdate = store.dispatch(
      'testWorkflowActions/updateDebounced',
      {
        page,
        workflowAction: openPage,
        values: { navigate_to_url: 'https://new.example.com' },
      }
    )
    await vi.advanceTimersByTimeAsync(0)

    expect(openPage.title).toBeUndefined()
    expect(openPage.navigate_to_url).toBe('https://new.example.com')
    expect(notification.title).toBe('New title')

    await vi.advanceTimersByTimeAsync(500)
    await Promise.all([notificationUpdate, openPageUpdate])

    const patches = Object.fromEntries(
      testApp.mock.history.patch.map((request) => [
        request.url,
        JSON.parse(request.data),
      ])
    )
    expect(patches).toEqual({
      'builder/workflow_action/1/': { title: 'New title' },
      'builder/workflow_action/2/': {
        navigate_to_url: 'https://new.example.com',
      },
    })
    expect(openPage.title).toBeUndefined()
    expect(notification.title).toBe('New title')
  })

  test('batches the changes made to the same action into one request', async () => {
    const first = store.dispatch('testWorkflowActions/updateDebounced', {
      page,
      workflowAction: notification,
      values: { title: 'New title' },
    })
    const second = store.dispatch('testWorkflowActions/updateDebounced', {
      page,
      workflowAction: notification,
      values: { description: 'Details' },
    })

    await vi.advanceTimersByTimeAsync(500)
    await Promise.all([first, second])

    expect(testApp.mock.history.patch).toHaveLength(1)
    expect(JSON.parse(testApp.mock.history.patch[0].data)).toEqual({
      title: 'New title',
      description: 'Details',
    })
  })
})
