import { getUndoRedoActionRequestConfig } from '@baserow/modules/database/utils/action'

export default (client) => {
  return {
    fetchAll(viewId) {
      return client.get(`/database/views/${viewId}/decoration/`)
    },
    create(viewId, values) {
      return client.post(`/database/views/${viewId}/decorations/`, values)
    },
    get(viewDecorationId) {
      return client.get(`/database/views/decoration/${viewDecorationId}/`)
    },
    update(viewDecorationId, values, undoRedoActionGroupId = null) {
      return client.patch(
        `/database/views/decoration/${viewDecorationId}/`,
        values,
        getUndoRedoActionRequestConfig({ undoRedoActionGroupId })
      )
    },
    delete(viewDecorationId) {
      return client.delete(`/database/views/decoration/${viewDecorationId}/`)
    },
  }
}
