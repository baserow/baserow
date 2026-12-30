export default (client) => ({
  listCalendars(integrationId, signal) {
    return client.get(`/integrations/google/${integrationId}/calendars/`, {
      signal,
    })
  },
})
