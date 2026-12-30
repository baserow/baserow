import { getUndoRedoActionRequestConfig } from '@baserow/modules/database/utils/action'

export default (client) => {
  return {
    fetchAll(viewId) {
      return client.get(`/database/views/${viewId}/sortings/`)
    },
    create(viewId, values, undoRedoActionGroupId = null) {
      const config = getUndoRedoActionRequestConfig({ undoRedoActionGroupId })
      return client.post(`/database/views/${viewId}/sortings/`, values, config)
    },
    get(viewSortId) {
      return client.get(`/database/views/sort/${viewSortId}/`)
    },
    update(viewSortId, values, undoRedoActionGroupId = null) {
      const config = getUndoRedoActionRequestConfig({ undoRedoActionGroupId })
      return client.patch(`/database/views/sort/${viewSortId}/`, values, config)
    },
    delete(viewSortId) {
      return client.delete(`/database/views/sort/${viewSortId}/`)
    },
    prioritize(viewId, viewSortIds) {
      return client.post(`/database/views/${viewId}/sortings/prioritize/`, {
        view_sort_ids: viewSortIds,
      })
    },
  }
}
