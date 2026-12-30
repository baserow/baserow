import { getUndoRedoActionRequestConfig } from '@baserow/modules/database/utils/action'

export default (client) => {
  return {
    fetchAll(viewId) {
      return client.get(`/database/views/${viewId}/group_bys/`)
    },
    create(viewId, values, undoRedoActionGroupId = null) {
      const config = getUndoRedoActionRequestConfig({ undoRedoActionGroupId })
      return client.post(`/database/views/${viewId}/group_bys/`, values, config)
    },
    get(viewGroupById) {
      return client.get(`/database/views/group_by/${viewGroupById}/`)
    },
    update(viewGroupById, values, undoRedoActionGroupId = null) {
      const config = getUndoRedoActionRequestConfig({ undoRedoActionGroupId })
      return client.patch(
        `/database/views/group_by/${viewGroupById}/`,
        values,
        config
      )
    },
    delete(viewGroupById) {
      return client.delete(`/database/views/group_by/${viewGroupById}/`)
    },
    prioritize(viewId, viewGroupByIds) {
      return client.post(`/database/views/${viewId}/group_bys/prioritize/`, {
        view_group_by_ids: viewGroupByIds,
      })
    },
  }
}
