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
    getCommentThreads(pageId) {
      return client.get(`/docs/pages/${pageId}/comment-threads/`)
    },
    // `anchor` and `quote` are empty for a comment on the whole page.
    createCommentThread(pageId, { anchor = '', quote = '', message }) {
      return client.post(`/docs/pages/${pageId}/comment-threads/`, {
        anchor,
        quote,
        message,
      })
    },
    resolveCommentThread(threadId, resolved) {
      return client.patch(`/docs/comment-threads/${threadId}/`, { resolved })
    },
    replyToCommentThread(threadId, message) {
      return client.post(`/docs/comment-threads/${threadId}/comments/`, {
        message,
      })
    },
    updateComment(commentId, message) {
      return client.patch(`/docs/comments/${commentId}/`, { message })
    },
    deleteComment(commentId) {
      return client.delete(`/docs/comments/${commentId}/`)
    },
  }
}
