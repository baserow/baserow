import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import { seedWorkspaces } from '@baserow/test/helpers/store'
import McpEndpointSettings from '@baserow/modules/core/components/settings/McpEndpointSettings.vue'

describe('McpEndpointSettings', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  async function mount() {
    testApp.mock.onGet('/mcp/oauth/connections/').reply(200, {
      mcp_url: 'https://api.example.com/mcp',
      connections: [],
    })
    testApp.mock.onGet('/mcp/endpoints/').reply(200, [])
    const wrapper = await testApp.mount(McpEndpointSettings)
    await flushPromises()
    return wrapper
  }

  const oauth = (wrapper) => wrapper.find('.mcp-oauth-connections')
  const endpoints = (wrapper) => wrapper.find('[data-test="mcp-endpoint-list"]')
  const deprecated = (wrapper) =>
    wrapper.find('[data-test="mcp-endpoint-deprecated"]')
  const tabs = (wrapper) =>
    wrapper.findAll(
      '.mcp-endpoint-settings__tabs > .tabs__header > .tabs__item'
    )

  test('warns that endpoints are deprecated', async () => {
    const wrapper = await mount()

    await tabs(wrapper)[1].trigger('click')

    expect(deprecated(wrapper).isVisible()).toBe(true)
    expect(deprecated(wrapper).text()).toContain(
      'mcpEndpointSettings.deprecatedMessage'
    )
  })

  test('only lists endpoints whose workspace is in the store', async () => {
    await seedWorkspaces(testApp.store, [{ id: 1, name: 'First' }])
    testApp.mock.onGet('/mcp/oauth/connections/').reply(200, {
      mcp_url: 'https://api.example.com/mcp',
      connections: [],
    })
    testApp.mock.onGet('/mcp/endpoints/').reply(200, [
      { id: 1, name: 'Current', key: 'a', workspace_id: 1 },
      { id: 2, name: 'Later', key: 'b', workspace_id: 2 },
    ])
    const wrapper = await testApp.mount(McpEndpointSettings)
    await flushPromises()
    await tabs(wrapper)[1].trigger('click')

    expect(endpoints(wrapper).text()).toContain('Current')
    expect(endpoints(wrapper).text()).not.toContain('Later')

    // The workspaces can load after the endpoints, for example on the API docs.
    await testApp.store.dispatch('workspace/forceCreate', {
      id: 2,
      name: 'Second',
    })
    await flushPromises()
    expect(endpoints(wrapper).text()).toContain('Later')

    // The user is removed from a workspace while the settings are open.
    testApp.store.commit('workspace/DELETE_ITEM', 1)
    await flushPromises()
    expect(endpoints(wrapper).text()).not.toContain('Current')
    expect(endpoints(wrapper).text()).toContain('Later')
  })

  test('switches between the OAuth and endpoint tabs', async () => {
    const wrapper = await mount()

    expect(tabs(wrapper).map((tab) => tab.text())).toEqual([
      'mcpEndpointSettings.oauthTab',
      'mcpEndpointSettings.endpointTab',
    ])
    expect(oauth(wrapper).isVisible()).toBe(true)
    expect(endpoints(wrapper).isVisible()).toBe(false)

    await tabs(wrapper)[1].trigger('click')

    expect(oauth(wrapper).isVisible()).toBe(false)
    expect(endpoints(wrapper).isVisible()).toBe(true)
  })

  test('opens the endpoints tab when the OAuth connections fail to load', async () => {
    testApp.mock.onGet('/mcp/oauth/connections/').reply(500)
    testApp.mock.onGet('/mcp/endpoints/').reply(200, [])
    const wrapper = await testApp.mount(McpEndpointSettings)
    await flushPromises()

    expect(endpoints(wrapper).isVisible()).toBe(true)
    expect(wrapper.find('.loading').exists()).toBe(false)
  })
})
