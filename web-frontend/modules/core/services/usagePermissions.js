export default (client) => ({
  /**
   * List eligible delegates using the current search and a page size of 50.
   * @param {number} workspaceId
   * @param {number} page One-based page number.
   * @param {string} search
   * @returns {Promise<import('axios').AxiosResponse>}
   */
  fetchSubjects(workspaceId, page, search) {
    return client.get(
      `/workspaces/${workspaceId}/usage-permissions-subjects/`,
      {
        params: { page, search, size: 50 },
      }
    )
  },
})
