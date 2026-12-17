/** The team, channel and chat pickers of the Teams actions. */
export default (client) => ({
  listTeams(integrationId, { signal } = {}) {
    return client.get(`/integrations/microsoft-teams/${integrationId}/teams/`, {
      signal,
    })
  },
  listChannels(integrationId, teamId, { signal } = {}) {
    return client.get(
      `/integrations/microsoft-teams/${integrationId}/teams/${encodeURIComponent(
        teamId
      )}/channels/`,
      { signal }
    )
  },
  listChats(integrationId, { signal } = {}) {
    return client.get(`/integrations/microsoft-teams/${integrationId}/chats/`, {
      signal,
    })
  },
})
