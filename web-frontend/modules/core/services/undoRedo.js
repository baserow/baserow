export default (client) => {
  return {
    undo(scopes, expectedGroupId) {
      return client.patch(
        '/user/undo/',
        { scopes },
        {
          params: { expected_group_id: expectedGroupId },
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
