import { StoreItemLookupError } from '@baserow/modules/core/errors'
import WorkspaceService from '@baserow/modules/core/services/workspace'
import { CORE_ACTION_SCOPES } from '@baserow/modules/core/utils/undoRedoConstants'
import PermissionsService from '@baserow/modules/core/services/permissions'
import RolesService from '@baserow/modules/core/services/roles'
import { pageFinished } from '@baserow/modules/core/utils/routing'
import { nextTick } from '#imports'

export function populateWorkspace(workspace) {
  workspace.identities ??= []
  workspace._ = {
    loading: false,
    selected: false,
    additionalLoading: false,
    permissionsLoaded: false,
    permissions: null,
    rolesLoaded: false,
    roles: null,
  }
  return workspace
}

export const getRoleTranslations = (registry) =>
  Object.values(registry.getAll('permissionManager')).reduce(
    (translations, manager) => ({
      ...translations,
      ...manager.getRolesTranslations(),
    }),
    {}
  )

const appendRoleTranslations = (roles, registry) => {
  const translationMap = getRoleTranslations(registry)
  return roles.map((role) => {
    if (translationMap[role.uid]) {
      const { uid, ...rest } = role
      return {
        uid,
        description: translationMap[role.uid].description,
        name: translationMap[role.uid].name,
        ...rest,
      }
    }
    return role
  })
}

export const state = () => ({
  loaded: false,
  loading: false,
  items: [],
  selected: {},
  selectRequestId: 0,
  userIdsInSelected: new Set(),
  aiModelRevisions: {},
  aiFeatureRevisions: {},
})

export const mutations = {
  INCREMENT_SELECT_REQUEST_ID(state) {
    state.selectRequestId += 1
  },
  SET_LOADED(state, loaded) {
    state.loaded = loaded
  },
  SET_LOADING(state, loading) {
    state.loading = loading
  },
  SET_ITEMS(state, items) {
    // Set some default values that we might need later.
    state.items = items.map((item) => {
      item = populateWorkspace(item)
      return item
    })
  },
  SET_ITEM_LOADING(state, { workspace, value }) {
    if (!Object.prototype.hasOwnProperty.call(workspace, '_')) {
      return
    }
    workspace._.loading = value
  },
  SET_ITEM_ADDITIONAL_LOADING(state, { workspace, value }) {
    if (!Object.prototype.hasOwnProperty.call(workspace, '_')) {
      return
    }
    workspace._.additionalLoading = value
  },
  ADD_ITEM(state, item) {
    item = populateWorkspace(item)
    state.items.push(item)
  },
  UPDATE_ITEM(state, { id, values }) {
    const index = state.items.findIndex((item) => item.id === id)
    Object.assign(state.items[index], state.items[index], values)
  },
  BUMP_AI_MODEL_REVISIONS(state, workspaceIds) {
    for (const workspaceId of workspaceIds) {
      state.aiModelRevisions[workspaceId] =
        (state.aiModelRevisions[workspaceId] || 0) + 1
    }
  },
  BUMP_AI_FEATURE_REVISIONS(state, workspaceIds) {
    for (const workspaceId of workspaceIds) {
      state.aiFeatureRevisions[workspaceId] =
        (state.aiFeatureRevisions[workspaceId] || 0) + 1
    }
  },
  CLEAR_AI_REVISIONS(state) {
    state.aiModelRevisions = {}
    state.aiFeatureRevisions = {}
  },
  ORDER_ITEMS(state, order) {
    state.items.forEach((workspace) => {
      const index = order.findIndex((value) => value === workspace.id)
      workspace.order = index === -1 ? 0 : index + 1
    })
  },
  DELETE_ITEM(state, id) {
    const index = state.items.findIndex((item) => item.id === id)
    state.items.splice(index, 1)
  },
  SET_SELECTED(state, workspace) {
    Object.values(state.items).forEach((item) => {
      item._.selected = false
    })
    workspace._.selected = true
    state.selected = workspace
    state.userIdsInSelected = new Set(workspace.users?.map((u) => u.user_id))
  },
  UNSELECT(state) {
    Object.values(state.items).forEach((item) => {
      item._.selected = false
    })
    state.selected = {}
  },
  ADD_WORKSPACE_USER(state, { workspaceId, values }) {
    const workspaceIndex = state.items.findIndex(
      (item) => item.id === workspaceId
    )
    if (workspaceIndex !== -1) {
      state.items[workspaceIndex].users.push(values)
      state.userIdsInSelected.add(values.user_id)
    }
  },
  UPDATE_WORKSPACE_USER(state, { workspaceId, id, values }) {
    const workspaceIndex = state.items.findIndex(
      (item) => item.id === workspaceId
    )
    if (workspaceIndex === -1) {
      return
    }
    const usersIndex = state.items[workspaceIndex].users.findIndex(
      (item) => item.id === id
    )
    if (usersIndex === -1) {
      return
    }
    Object.assign(
      state.items[workspaceIndex].users[usersIndex],
      state.items[workspaceIndex].users[usersIndex],
      values
    )
  },
  DELETE_WORKSPACE_USER(state, { workspaceId, id }) {
    const workspaceIndex = state.items.findIndex(
      (item) => item.id === workspaceId
    )
    if (workspaceIndex === -1) {
      return
    }
    const usersIndex = state.items[workspaceIndex].users.findIndex(
      (item) => item.id === id
    )
    if (usersIndex === -1) {
      return
    }
    const user = state.items[workspaceIndex].users[usersIndex]
    state.userIdsInSelected.delete(user.user_id)
    state.items[workspaceIndex].users.splice(usersIndex, 1)
  },
  UPSERT_WORKSPACE_IDENTITY(state, { workspaceId, identity }) {
    const workspace = state.items.find((item) => item.id === workspaceId)
    if (!workspace) {
      return
    }
    workspace.identities ??= []
    const existing = workspace.identities.find(
      (item) => item.id === identity.id
    )
    if (existing) {
      Object.assign(existing, identity)
    } else {
      workspace.identities.push(identity)
    }
  },
  DELETE_WORKSPACE_IDENTITY(state, { workspaceId, identityId }) {
    const workspace = state.items.find((item) => item.id === workspaceId)
    if (workspace?.identities) {
      workspace.identities = workspace.identities.filter(
        (identity) => identity.id !== identityId
      )
    }
  },
  UPDATE_IDENTITIES_COUNT(state, { workspaceId, delta }) {
    const workspace = state.items.find((item) => item.id === workspaceId)
    if (workspace !== undefined && workspace.identities_count !== undefined) {
      workspace.identities_count = Math.max(
        0,
        workspace.identities_count + delta
      )
    }
  },
  SET_PERMISSIONS(state, { workspaceId, permissions }) {
    const workspaceIndex = state.items.findIndex(
      (item) => item.id === workspaceId
    )
    if (workspaceIndex === -1) {
      return
    }
    state.items[workspaceIndex]._.permissions = permissions
    state.items[workspaceIndex]._.permissionsLoaded = true
  },
  SET_ROLES(state, { workspaceId, roles }) {
    const workspaceIndex = state.items.findIndex(
      (item) => item.id === workspaceId
    )
    if (workspaceIndex === -1) {
      return
    }
    state.items[workspaceIndex]._.roles = roles
    state.items[workspaceIndex]._.rolesLoaded = true
  },
}

export const actions = {
  /**
   * If not already loading or loaded it will trigger the fetchAll action which
   * will load all the workspaces for the user.
   */
  async loadAll({ state, dispatch }) {
    if (!state.loaded && !state.loading) {
      await dispatch('fetchAll')
    }
  },
  /**
   * Clears all the selected workspaces. Can be used when logging off.
   */
  clearAll({ commit, dispatch }) {
    commit('SET_ITEMS', [])
    commit('CLEAR_AI_REVISIONS')
    commit('UNSELECT')
    commit('SET_LOADED', false)
    return dispatch('application/clearAll', undefined, { root: true })
  },
  /**
   * Changes the loading state of a specific workspace.
   */
  setItemLoading({ commit }, { workspace, value }) {
    commit('SET_ITEM_LOADING', { workspace, value })
  },
  /**
   * Fetches all the workspaces of an authenticated user.
   */
  async fetchAll({ commit, dispatch, state }) {
    const { $client } = this
    const requestModelRevisions = { ...state.aiModelRevisions }
    const requestFeatureRevisions = { ...state.aiFeatureRevisions }
    commit('SET_LOADING', true)

    try {
      const { data } = await WorkspaceService($client).fetchAll()
      const workspaces = data.map((workspace) => {
        const current = state.items.find((item) => item.id === workspace.id)
        if (current === undefined) {
          return workspace
        }
        if (
          state.aiModelRevisions[workspace.id] !==
          requestModelRevisions[workspace.id]
        ) {
          workspace.generative_ai_models_enabled =
            current.generative_ai_models_enabled
        }
        if (
          state.aiFeatureRevisions[workspace.id] !==
          requestFeatureRevisions[workspace.id]
        ) {
          workspace.ai_features = current.ai_features
        }
        return workspace
      })
      commit('SET_LOADED', true)
      commit('SET_ITEMS', workspaces)
    } catch (error) {
      commit('SET_ITEMS', [])
    }
    commit('SET_LOADING', false)

    if (state.items.length > 0) {
      // Every workspace contains an unread notifications count for the user,
      // so let's update that.
      dispatch(
        'notification/setPerWorkspaceUnreadCount',
        { workspaces: state.items },
        { root: true }
      )
    }
  },
  /**
   * Applies enabled AI models delivered by a realtime event, so a workspace
   * scoped provider change costs no request.
   */
  forceUpdateGenerativeAIModels(
    { commit, getters },
    { workspaceId, generativeAIModelsEnabled, aiFeatures }
  ) {
    if (getters.get(workspaceId) === undefined) {
      return
    }
    commit('BUMP_AI_MODEL_REVISIONS', [workspaceId])
    if (aiFeatures !== undefined) {
      commit('BUMP_AI_FEATURE_REVISIONS', [workspaceId])
    }
    commit('UPDATE_ITEM', {
      id: workspaceId,
      values: {
        generative_ai_models_enabled: generativeAIModelsEnabled || {},
        ...(aiFeatures === undefined ? {} : { ai_features: aiFeatures }),
      },
    })
  },
  /**
   * Refreshes enabled AI models for every locally loaded workspace without
   * replacing local UI and permission state.
   */
  async refreshAllGenerativeAIModels({ commit, getters, state }, options = {}) {
    const { $client } = this
    const workspaceIds = state.items.map((workspace) => workspace.id)
    commit('BUMP_AI_MODEL_REVISIONS', workspaceIds)
    commit('BUMP_AI_FEATURE_REVISIONS', workspaceIds)
    const requestModelRevisions = Object.fromEntries(
      workspaceIds.map((workspaceId) => [
        workspaceId,
        state.aiModelRevisions[workspaceId],
      ])
    )
    const requestFeatureRevisions = Object.fromEntries(
      workspaceIds.map((workspaceId) => [
        workspaceId,
        state.aiFeatureRevisions[workspaceId],
      ])
    )
    const { data } = await WorkspaceService($client).fetchAll(
      options?.realtimeRecovery === true
    )

    for (const refreshedWorkspace of data) {
      if (
        getters.get(refreshedWorkspace.id) === undefined ||
        requestModelRevisions[refreshedWorkspace.id] === undefined
      ) {
        continue
      }
      const values = {}
      if (
        state.aiModelRevisions[refreshedWorkspace.id] ===
        requestModelRevisions[refreshedWorkspace.id]
      ) {
        values.generative_ai_models_enabled =
          refreshedWorkspace.generative_ai_models_enabled || {}
      }
      if (
        state.aiFeatureRevisions[refreshedWorkspace.id] ===
        requestFeatureRevisions[refreshedWorkspace.id]
      ) {
        values.ai_features = refreshedWorkspace.ai_features || {}
      }
      if (Object.keys(values).length > 0) {
        commit('UPDATE_ITEM', {
          id: refreshedWorkspace.id,
          values,
        })
      }
    }
    return data
  },
  /**
   * Refreshes the enabled AI models for one workspace.
   */
  async refreshGenerativeAIModels({ dispatch }, workspaceId) {
    const data = await dispatch('refreshAllGenerativeAIModels')
    const refreshedWorkspace = data.find(
      (workspace) => workspace.id === workspaceId
    )
    if (refreshedWorkspace === undefined) {
      return null
    }

    return refreshedWorkspace.generative_ai_models_enabled || {}
  },
  /**
   * Creates a new workspace with the given values.
   */
  async create({ commit, dispatch }, values) {
    const { $registry, $client } = this
    const { data } = await WorkspaceService($client).create(values)
    dispatch('forceCreate', data)
    return data
  },
  /**
   * Forcefully create an item in the store without making a call to the server.
   */
  forceCreate({ commit, getters }, values) {
    // A tab can already have the workspace, for example when its workspaces were
    // fetched after it was created but before the `group_created` event arrived.
    if (getters.get(values.id) !== undefined) {
      return
    }
    commit('ADD_ITEM', values)
  },
  /**
   * Updates the values of the workspace with the provided id.
   */
  async update({ commit, dispatch }, { workspace, values }) {
    const { $registry, $client } = this
    const { data } = await WorkspaceService($client).update(
      workspace.id,
      values
    )
    // Create a dict with only the values we want to update.
    const update = Object.keys(values).reduce((result, key) => {
      result[key] = data[key]
      return result
    }, {})
    dispatch('forceUpdate', { workspace, values: update })
  },
  /**
   * Forcefully update the item in the store without making a call to the server.
   */
  forceUpdate({ commit }, { workspace, values }) {
    commit('UPDATE_ITEM', { id: workspace.id, values })
  },
  /**
   * Forcefully reorders the items in the store without making a call to the server.
   */
  forceOrder({ commit }, order) {
    commit('ORDER_ITEMS', order)
  },
  /**
   * Updates the order of the workspaces for the current user.
   */
  async order({ commit, getters }, { order, oldOrder }) {
    const { $registry, $client } = this
    commit('ORDER_ITEMS', order)

    try {
      await WorkspaceService($client).order(order)
    } catch (error) {
      commit('ORDER_ITEMS', oldOrder)
      throw error
    }
  },
  /**
   * Makes the current authenticated user leave the workspace.
   */
  async leave({ commit, dispatch }, workspace) {
    const { $registry, $client } = this

    await WorkspaceService($client).leave(workspace.id)
    await dispatch('forceDelete', workspace)
  },
  /**
   * Deletes an existing workspace with the provided id.
   */
  async delete({ commit, dispatch }, workspace) {
    const { $registry, $client } = this

    try {
      await WorkspaceService($client).delete(workspace.id)
      await dispatch('forceDelete', workspace)
    } catch (error) {
      // If the workspace to delete wasn't found we can just delete it from the
      // state.
      if (error.response && error.response.status === 404) {
        await dispatch('forceDelete', workspace)
      } else {
        throw error
      }
    }
  },
  /**
   * Forcefully remove the workspace from the items  without calling the server. The
   * delete event is also called for all the applications that are in the
   * workspace. This is needed so that we can redirect the user to another page if for
   * example a Table is open that has been deleted because the workspace has been deleted.
   */
  async forceDelete({ commit, dispatch, rootGetters }, workspace) {
    dispatch('job/deleteForWorkspace', workspace, { root: true })
    this.$bus.$emit('workspace-deleted', { workspace })
    // The shared application isn't in the list, but it goes with the workspace too.
    const applications = [
      ...rootGetters['application/getAllOfWorkspace'](workspace),
      rootGetters['application/getSharedApplication'](workspace),
    ].filter(Boolean)
    applications.forEach((application) => {
      return dispatch('application/forceDelete', application, { root: true })
    })

    if (workspace._.selected) {
      // Navigate to the all workspaces homepage if selected because any of those
      // related pages can't be accessed anymore.
      await dispatch('unselect', workspace)
      // Pushing the current route doesn't navigate, so the page never finishes.
      if (this.$router.currentRoute.value.name !== 'all-workspaces') {
        await this.$router.push({ name: 'all-workspaces' })
        await pageFinished(this.app)
        await nextTick()
      }
    }

    commit('DELETE_ITEM', workspace.id)
  },
  async forceFetchPermissions({ commit }, workspace) {
    const { $registry, $client } = this

    const { data } = await PermissionsService($client).get(workspace)
    commit('SET_PERMISSIONS', {
      workspaceId: workspace.id,
      permissions: data,
    })
  },
  async fetchPermissions({ commit, dispatch }, workspace) {
    // The permissions only have to be loaded once.
    if (workspace._.permissionsLoaded) {
      return
    }

    commit('SET_ITEM_ADDITIONAL_LOADING', { workspace, value: true })
    try {
      await dispatch('forceFetchPermissions', workspace)
    } finally {
      commit('SET_ITEM_ADDITIONAL_LOADING', { workspace, value: false })
    }
  },
  async fetchRoles({ dispatch }, workspace) {
    if (!workspace._.rolesLoaded) {
      await dispatch('forceRefreshRoles', workspace)
    }
  },
  async forceRefreshRoles({ commit, getters }, workspace) {
    const { $registry, $hasFeature, $client } = this

    commit('SET_ITEM_ADDITIONAL_LOADING', { workspace, value: true })

    try {
      const { data } = await RolesService($client, $hasFeature, $registry).get(
        workspace
      )
      const translatedRoles = appendRoleTranslations(data, $registry)
      commit('SET_ROLES', { workspaceId: workspace.id, roles: translatedRoles })
    } finally {
      commit('SET_ITEM_ADDITIONAL_LOADING', { workspace, value: false })
    }
  },
  async fetchPermissionsAndRoles({ dispatch }, workspace) {
    await dispatch('fetchPermissions', workspace)
    await dispatch('fetchRoles', workspace)
  },
  async select({ commit, dispatch, state }, workspace) {
    commit('INCREMENT_SELECT_REQUEST_ID')
    const requestId = state.selectRequestId

    await dispatch('fetchPermissionsAndRoles', workspace)
    // Pages select without blocking the navigation, so a slower selection of the
    // workspace that was navigated away from can finish after the current one.
    // It must then not switch the selection and scopes back.
    if (requestId !== state.selectRequestId) {
      return workspace
    }
    commit('SET_SELECTED', workspace)
    dispatch(
      'undoRedo/updateCurrentScopeSet',
      CORE_ACTION_SCOPES.workspace(workspace.id),
      {
        root: true,
      }
    )
    dispatch('notification/setWorkspace', { workspace }, { root: true })
    return workspace
  },
  /**
   * Select a workspace by a given workspace id.
   */
  selectById({ dispatch, getters }, id) {
    const workspace = getters.get(id)
    if (workspace === undefined) {
      throw new StoreItemLookupError(`Workspace with id ${id} is not found.`)
    }
    return dispatch('select', workspace)
  },
  /**
   * Unselect a workspace if selected and clears all the fetched applications.
   */
  unselect({ commit, dispatch, getters }, workspace) {
    commit('UNSELECT', {})
    dispatch(
      'undoRedo/updateCurrentScopeSet',
      CORE_ACTION_SCOPES.workspace(null),
      {
        root: true,
      }
    )
    return dispatch('application/clearAll', workspace, { root: true })
  },
  /**
   * Forcefully adds a workspace user in the list of workspace's users.
   */
  forceAddWorkspaceUser({ commit }, { workspaceId, values }) {
    commit('ADD_WORKSPACE_USER', { workspaceId, values })
  },
  /**
   * Forcefully updates a workspace user in the list of workspace's users
   * and updates workspace's permissions attr if the workspace user is the
   * same as the current user.
   */
  forceUpdateWorkspaceUser(
    { commit, rootGetters },
    { workspaceId, id, values }
  ) {
    commit('UPDATE_WORKSPACE_USER', { workspaceId, id, values })
    const userId = rootGetters['auth/getUserId']

    if (values.user_id === userId) {
      commit('UPDATE_ITEM', {
        id: workspaceId,
        values: { permissions: values.permissions },
      })
    }
  },
  /**
   * Forcefully updates user's properties based on userId across all workspace users
   * of all workspaces. Can be used e.g. to change the user's name across all workspace
   * users that represent the same user in the system.
   */
  forceUpdateWorkspaceUserAttributes(
    { commit, rootGetters },
    { userId, values }
  ) {
    const workspaces = rootGetters['workspace/getAll']
    for (const workspace of workspaces) {
      const usersIndex = workspace.users.findIndex(
        (item) => item.user_id === userId
      )
      if (usersIndex !== -1) {
        commit('UPDATE_WORKSPACE_USER', {
          workspaceId: workspace.id,
          id: workspace.users[usersIndex].id,
          values,
        })
      }
    }
  },
  /**
   * Forcefully deletes a workspace user in the list of workspace's users. If the
   * workspace user is the current user, the whole workspace is removed.
   */
  async forceDeleteWorkspaceUser(
    { commit, dispatch, getters, rootGetters },
    { workspaceId, id, values }
  ) {
    const userId = rootGetters['auth/getUserId']
    if (values.user_id === userId) {
      const workspace = getters.get(workspaceId)
      if (workspace !== undefined) {
        await dispatch('forceDelete', workspace)
      }
    } else {
      commit('DELETE_WORKSPACE_USER', { workspaceId, id })
    }
  },
  updateIdentitiesCount({ commit }, { workspaceId, delta }) {
    commit('UPDATE_IDENTITIES_COUNT', { workspaceId, delta })
  },
  /**
   * Forcefully deletes a user by deleting various user workspace instances
   * in all workspaces where the user is present.
   */
  forceDeleteUser({ commit, rootGetters }, { userId }) {
    const workspaces = rootGetters['workspace/getAll']
    for (const workspace of workspaces) {
      const usersIndex = workspace.users.findIndex(
        (item) => item.user_id === userId
      )
      if (usersIndex !== -1) {
        commit('DELETE_WORKSPACE_USER', {
          workspaceId: workspace.id,
          id: workspace.users[usersIndex].id,
        })
      }
    }
  },
}

export const getters = {
  isLoaded(state) {
    return state.loaded
  },
  isLoading(state) {
    return state.loading
  },
  get: (state) => (id) => {
    return state.items.find((item) => item.id === id)
  },
  getAll(state) {
    return state.items
  },
  getAllSorted(state) {
    return state.items.map((g) => g).sort((a, b) => a.order - b.order)
  },
  getSelected(state, getters) {
    // Return empty object if no workspace is selected to avoid throwing
    // Components should check hasOwnProperty('id') before using
    if (!Object.prototype.hasOwnProperty.call(state.selected, 'id')) {
      return {}
    }
    return getters['get'](state.selected.id)
  },
  selectedId(state) {
    if (!Object.prototype.hasOwnProperty.call(state.selected, 'id')) {
      throw new Error('There is no selected workspace.')
    }

    return state.selected.id
  },
  selectedWorkspace(state) {
    if (!Object.prototype.hasOwnProperty.call(state.selected, 'id')) {
      throw new Error('There is no selected workspace.')
    }

    return state.selected
  },
  isUserIdMemberOfSelectedWorkspace: (state) => (userId) => {
    return state.userIdsInSelected.has(parseInt(userId))
  },
  getCollaboratorsByWorkspace(state) {
    const collaborators = {}
    for (const workspace of state.items) {
      collaborators[workspace.id] = [
        ...(workspace.users || []),
        ...(workspace.identities || []).map((identity) => ({
          ...identity,
          user_id: identity.id,
          user_type: 'identity',
        })),
      ]
    }
    return collaborators
  },
  getAllCollaborators(state, getters) {
    return Object.fromEntries(
      Object.values(getters.getCollaboratorsByWorkspace)
        .flat()
        .map((collaborator) => [collaborator.user_id, collaborator])
    )
  },
  getCollaborators: (state, getters) => (workspaceId) => {
    return workspaceId === undefined
      ? Object.values(getters.getAllCollaborators)
      : getters.getCollaboratorsByWorkspace[workspaceId] || []
  },
  getCollaboratorById: (state, getters) => (userId) => {
    return getters.getAllCollaborators[userId]
  },
  getAllUsers(state) {
    const users = {}
    for (const workspace of state.items) {
      for (const user of workspace.users) {
        users[user.user_id] = user
      }
    }
    return users
  },
  getAllUsersByEmail(state) {
    const users = {}
    for (const workspace of state.items) {
      for (const user of workspace.users) {
        users[user.email] = user
      }
    }
    return users
  },
  getUserById: (state, getters) => (userId) => {
    const users = getters.getAllUsers
    return users[userId]
  },
  getUserByEmail: (state, getters) => (email) => {
    const users = getters.getAllUsersByEmail
    return users[email]
  },
  haveWorkspacePermissionsBeenLoaded: (state, getters) => (workspaceId) => {
    return getters.get(workspaceId)._.permissionsLoaded
  },
  getAllPermissions: (state, getters) => (workspaceId) => {
    const workspace = getters.get(workspaceId)
    if (!workspace) {
      return null
    }
    return workspace._.permissions
  },
}

export default {
  namespaced: true,
  state,
  getters,
  actions,
  mutations,
}
