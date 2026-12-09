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
  /**
   * The tables of the database of an object running a PostgreSQL query, e.g. a
   * builder data source or an automation node, read with its integration's
   * credentials. `target` is `{ kind, id }`.
   */
  getTables({ kind, id }) {
    return client.get(`/integrations/postgresql/target/${kind}/${id}/tables/`)
  },
  /**
   * The columns, primary key and foreign keys of a table of the database of an
   * object running a PostgreSQL query.
   */
  getTable({ kind, id }, table) {
    return client.get(`/integrations/postgresql/target/${kind}/${id}/table/`, {
      params: { table },
    })
  },
})
