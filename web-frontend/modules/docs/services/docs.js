export default (client) => {
  return {
    createPage(docsId, title = '') {
      return client.post(`/docs/${docsId}/pages/`, { title })
    },
    updatePage(pageId, title) {
      return client.patch(`/docs/pages/${pageId}/`, { title })
    },
    deletePage(pageId) {
      return client.delete(`/docs/pages/${pageId}/`)
    },
    orderPages(docsId, pageIds) {
      return client.post(`/docs/${docsId}/pages/order/`, { page_ids: pageIds })
    },
    getContent(pageId) {
      return client.get(`/docs/pages/${pageId}/content/`)
    },
    sendUpdate(pageId, content) {
      return client.post(`/docs/pages/${pageId}/content/`, { content })
    },
  }
}
