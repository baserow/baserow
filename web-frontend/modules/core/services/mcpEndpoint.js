export default (client) => {
  return {
    fetchAll() {
      return client.get('/mcp/endpoints/')
    },
    update(endpointId, values) {
      return client.patch(`/mcp/endpoint/${endpointId}/`, values)
    },
    delete(endpointId) {
      return client.delete(`/mcp/endpoint/${endpointId}/`)
    },
  }
}
