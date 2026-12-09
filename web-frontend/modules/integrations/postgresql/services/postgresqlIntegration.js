/** Endpoints of PostgreSQL integrations. */
export default (client) => ({
  /**
   * Tests a saved integration. `values` are tried instead of the saved
   * settings; a blank password is the saved one.
   */
  testConnection(integrationId, values = {}) {
    return client.post(
      `/integrations/postgresql/${integrationId}/test/`,
      values
    )
  },
  /** Tests settings that aren't saved yet, for a new integration. */
  testUnsavedConnection(applicationId, values) {
    return client.post('/integrations/postgresql/test/', {
      application_id: applicationId,
      ...values,
    })
  },
})
