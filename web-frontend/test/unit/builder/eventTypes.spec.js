import { Event } from '@baserow/modules/builder/eventTypes'
import { FormContainerElementType } from '@baserow/modules/builder/elementTypes'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

describe('Builder event types', () => {
  test('submit actions receive the form subtree scope', async () => {
    const execute = vi.fn().mockResolvedValue(null)
    const app = {
      $i18n: { t: (key) => key },
      $registry: {
        get: (name) =>
          name === 'element'
            ? { uniqueElementId: () => 'form-1' }
            : { execute },
      },
      $store: {
        dispatch: vi.fn(),
        getters: { 'page/getSharedPage': () => ({ id: 2 }) },
      },
    }
    const event = FormContainerElementType.prototype.getEvents.call({ app })[0]

    await event.fire({
      workflowActions: [{ id: 1, type: 'test' }],
      applicationContext: {
        builder: {},
        page: { id: 1 },
        element: { id: 1, type: 'form_container' },
        dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
      },
    })

    expect(execute.mock.calls[0][0].applicationContext.dataScope).toBe(
      DATA_SCOPES.INCLUDE_TARGET_ELEMENT
    )
  })

  test('handles a workflow action whose data source no longer exists', async () => {
    const page = { id: 1, elements: [] }
    const sharedPage = { id: 2, elements: [] }
    const workflowAction = {
      id: 3,
      type: 'refresh_data_source',
      data_source_id: 4,
    }
    const workflowActionType = {
      label: 'Refresh data source',
      execute: vi.fn(({ applicationContext }) => {
        return applicationContext.workflowActionContext.dataSourcePage.elements
      }),
    }
    const app = {
      $i18n: { t: (key) => key },
      $registry: {
        get: vi.fn((registryName) => {
          if (registryName === 'element') {
            return { uniqueElementId: () => 'element-5' }
          }
          return workflowActionType
        }),
        getAll: vi.fn(() => []),
      },
      $store: {
        dispatch: vi.fn(),
        getters: {
          'page/getSharedPage': () => sharedPage,
          'dataSource/getPagesDataSourceById': () => undefined,
        },
      },
    }
    const event = new Event({ app, name: 'submit', label: 'Submit' })

    await expect(
      event.fire({
        workflowActions: [workflowAction],
        applicationContext: {
          builder: { id: 6 },
          element: { id: 5, type: 'form_container' },
          page,
        },
      })
    ).resolves.toBeUndefined()

    expect(app.$store.dispatch).toHaveBeenCalledWith(
      'builderToast/error',
      expect.objectContaining({
        message:
          'builderToast.errorWorkflowActionDispatchbuilderToast.defaultMessage',
      })
    )
    expect(app.$store.dispatch).toHaveBeenLastCalledWith(
      'builderWorkflowAction/setDispatching',
      {
        workflowAction,
        dispatchedById: null,
        isDispatching: false,
      }
    )
  })

  test.each([
    ['the main page, whose modal controller has no session', false, 3],
    ['a page modal that stays open', false, 3],
    ['a page modal closed while an action runs', true, 1],
  ])(
    'runs the actions of %s',
    async (label, closedByFirstAction, expectedCount) => {
      let active = true
      const pageModal = label.startsWith('the main page')
        ? { open: vi.fn(), close: vi.fn() }
        : {
            get active() {
              return active
            },
          }
      const executed = []
      const app = {
        $i18n: { t: (key) => key },
        $registry: {
          get: (name, type) =>
            name === 'element'
              ? { uniqueElementId: () => 'button-1' }
              : {
                  execute: () => {
                    executed.push(type)
                    if (closedByFirstAction) {
                      active = false
                    }
                  },
                },
        },
        $store: {
          dispatch: vi.fn(),
          getters: { 'page/getSharedPage': () => ({ id: 2 }) },
        },
      }
      const event = new Event({ app, name: 'click', label: 'Click' })

      await event.fire({
        workflowActions: [
          { id: 1, type: 'first' },
          { id: 2, type: 'second' },
          { id: 3, type: 'third' },
        ],
        applicationContext: {
          builder: {},
          page: { id: 1 },
          element: { id: 1, type: 'button' },
          pageModal,
        },
      })

      expect(executed).toEqual(
        ['first', 'second', 'third'].slice(0, expectedCount)
      )
    }
  )
})
