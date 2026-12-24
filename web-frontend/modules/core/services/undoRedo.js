export default (client) => {
  return {
    undo(scopes, untilGroupId) {
      return client.patch(
        '/user/undo/',
        { scopes },
        {
          params: { until_group_id: untilGroupId },
        }
      )
    },
    redo(scopes) {
      return client.patch(`/user/redo/`, {
        scopes,
      })
    },
  }
}
