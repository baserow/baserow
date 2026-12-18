import { TestApp } from '@baserow/test/helpers/testApp'
import {
  CORE_ACTION_SCOPES,
  getSidebarActionScopes,
} from '@baserow/modules/core/utils/undoRedoConstants'
import { SIDEBAR_TYPES } from '@baserow/modules/core/utils/constants'

describe('undoRedo scopes', () => {
  let testApp = null
  let store = null

  beforeEach(() => {
    testApp = new TestApp()
    store = testApp.store
  })

  afterEach(() => {
    testApp.afterEach()
  })

  test('undo from a reply sends its group and the current scopes', async () => {
    const group = 'e8266c4a-9c2b-4881-a6ee-a725007df31d'
    await store.dispatch('undoRedo/updateCurrentScopeSet', { application: 9 })
    testApp.mock
      .onPatch('/user/undo/')
      .reply(200, { result_code: 'NOTHING_TO_DO' })
    await store.dispatch('undoRedo/undo', { expectedActionGroupId: group })
    const [request] = testApp.mock.history.patch
    expect(request.params).toEqual({ expected_group_id: group })
    expect(JSON.parse(request.data)).toEqual({ scopes: { application: 9 } })
  })

  test('the all workspaces sidebar selects no workspace or application', () => {
    expect(
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.ALL_WORKSPACES,
        // Still selected in the store from a page visited before.
        workspaceId: 5,
        applicationId: 9,
      })
    ).toStrictEqual({ workspace: null, application: null })
  })

  test('the workspace sidebar sees the selected workspace and application', () => {
    expect(
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.WORKSPACE,
        workspaceId: 5,
        applicationId: 9,
      })
    ).toStrictEqual({ workspace: 5, application: 9 })
    expect(
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.WORKSPACE,
        workspaceId: 5,
        applicationId: null,
      })
    ).toStrictEqual({ workspace: 5, application: null })
  })

  test('switching sidebars replaces the previous surface scopes', () => {
    store.dispatch('undoRedo/updateCurrentScopeSet', CORE_ACTION_SCOPES.root())
    store.dispatch(
      'undoRedo/updateCurrentScopeSet',
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.WORKSPACE,
        workspaceId: 5,
        applicationId: 9,
      })
    )
    store.dispatch(
      'undoRedo/updateCurrentScopeSet',
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.ALL_WORKSPACES,
        workspaceId: 5,
        applicationId: 9,
      })
    )
    expect(store.getters['undoRedo/getCurrentScope']).toStrictEqual({
      root: true,
      workspace: null,
      application: null,
    })
    store.dispatch(
      'undoRedo/updateCurrentScopeSet',
      getSidebarActionScopes({
        sidebarType: SIDEBAR_TYPES.WORKSPACE,
        workspaceId: 5,
        applicationId: 9,
      })
    )
    expect(store.getters['undoRedo/getCurrentScope']).toStrictEqual({
      root: true,
      workspace: 5,
      application: 9,
    })
  })
})
