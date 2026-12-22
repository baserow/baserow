export default (client) => ({
  /**
   * List eligible delegates using the current search and a page size of 50.
   * @param {number} workspaceId
   * @param {number} page One-based page number.
   * @param {string} search
   * @param {Object} scope Application or integration being configured.
   * @returns {Promise<import('axios').AxiosResponse>}
   */
  fetchSubjects(workspaceId, page, search, scope = {}) {
    return client.get(
      `/workspaces/${workspaceId}/usage-permissions-subjects/`,
      {
        params: { ...scope, page, search, size: 50 },
      }
    )
  },
})
