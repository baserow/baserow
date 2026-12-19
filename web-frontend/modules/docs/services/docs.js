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
    // `keepalive` lets the request finish after the tab closes. It needs the
    // fetch adapter, and keeps the client's auth headers, unlike sendBeacon.
    sendUpdate(pageId, content, keepalive = false) {
      return client.post(
        `/docs/pages/${pageId}/content/`,
        { content },
        keepalive ? { adapter: 'fetch', fetchOptions: { keepalive: true } } : {}
      )
    },
  }
}
