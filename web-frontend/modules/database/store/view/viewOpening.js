/**
 * One store is reused by all the views of its type, so an answer can arrive when its
 * view is no longer open. The view id can't tell, because the same view can be opened
 * again. Every opening therefore gets its own id, and whatever was started in an
 * earlier opening must be dropped.
 */
export const state = () => ({
  openingId: 0,
  // The options that created fields got before the server's ones were known.
  defaultFieldOptions: {},
})

export function startViewOpening(state) {
  state.openingId += 1
  state.fieldOptions = {}
  state.defaultFieldOptions = {}
}

export const mutations = {
  START_OPENING: startViewOpening,
  SET_DEFAULT_FIELD_OPTIONS(state, { fieldId, values }) {
    state.defaultFieldOptions = {
      ...state.defaultFieldOptions,
      [fieldId]: { ...values },
    }
  },
}

export const actions = {
  /**
   * Stores the default options of a created field, unless a refresh that ran in the
   * meantime already stored the ones of the server.
   */
  async addDefaultFieldOptions({ commit, dispatch, state }, { field, values }) {
    if (field.id in state.fieldOptions) {
      return
    }
    commit('SET_DEFAULT_FIELD_OPTIONS', { fieldId: field.id, values })
    await dispatch('setFieldOptionsOfField', { field, values })
  },
}
