import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import { seedWorkspaces } from '@baserow/test/helpers/store'
import McpEndpointSettings from '@baserow/modules/core/components/settings/McpEndpointSettings.vue'
import McpEndpoint from '@baserow/modules/core/components/settings/McpEndpoint.vue'

const endpoint = {
  id: 1,
  name: 'Old endpoint',
  key: 'abc',
  workspace_id: 1,
}

describe('McpEndpointSettings', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  async function mount({ endpoints = [], oauthStatus = 200 } = {}) {
    await seedWorkspaces(testApp.store, [{ id: 1, name: 'Workspace' }])
    testApp.mock.onGet('/mcp/oauth/connections/').reply(oauthStatus, {
      mcp_url: 'https://api.example.com/mcp',
      connections: [],
    })
    testApp.mock.onGet('/mcp/endpoints/').reply(200, endpoints)
    const wrapper = await testApp.mount(McpEndpointSettings)
    await flushPromises()
    return wrapper
  }

  const oauth = (wrapper) => wrapper.find('.mcp-oauth-connections')
  const endpointList = (wrapper) =>
    wrapper.find('[data-test="mcp-endpoint-list"]')
  const deprecated = (wrapper) =>
    wrapper.find('[data-test="mcp-endpoint-deprecated"]')
  const tabs = (wrapper) =>
    wrapper.findAll(
      '.mcp-endpoint-settings__tabs > .tabs__header > .tabs__item'
    )

  test('shows only OAuth when the user has no endpoints', async () => {
    const wrapper = await mount()

    expect(tabs(wrapper)).toHaveLength(0)
    expect(oauth(wrapper).isVisible()).toBe(true)
    expect(endpointList(wrapper).exists()).toBe(false)
  })

  test('offers no way to create an endpoint', async () => {
    const wrapper = await mount({ endpoints: [endpoint] })

    await tabs(wrapper)[1].trigger('click')

    expect(wrapper.text()).not.toContain('createEndpoint')
    expect(wrapper.find('form').exists()).toBe(false)
  })

  test('lists existing endpoints with a deprecation warning', async () => {
    const wrapper = await mount({ endpoints: [endpoint] })

    expect(tabs(wrapper).map((tab) => tab.text())).toEqual([
      'mcpEndpointSettings.oauthTab',
      'mcpEndpointSettings.endpointTab',
    ])
    expect(oauth(wrapper).isVisible()).toBe(true)
    expect(endpointList(wrapper).isVisible()).toBe(false)

    await tabs(wrapper)[1].trigger('click')

    expect(oauth(wrapper).isVisible()).toBe(false)
    expect(endpointList(wrapper).isVisible()).toBe(true)
    expect(endpointList(wrapper).text()).toContain('Old endpoint')
    expect(deprecated(wrapper).text()).toContain(
      'mcpEndpointSettings.deprecatedMessage'
    )
  })

  test('goes back to OAuth only once the last endpoint is deleted', async () => {
    const other = { ...endpoint, id: 2, name: 'Other endpoint' }
    const wrapper = await mount({ endpoints: [endpoint, other] })
    await tabs(wrapper)[1].trigger('click')

    wrapper.findAllComponents(McpEndpoint)[0].vm.$emit('deleted')
    await flushPromises()

    expect(tabs(wrapper)).toHaveLength(2)
    expect(endpointList(wrapper).isVisible()).toBe(true)
    expect(endpointList(wrapper).text()).not.toContain('Old endpoint')
    expect(endpointList(wrapper).text()).toContain('Other endpoint')

    wrapper.findAllComponents(McpEndpoint)[0].vm.$emit('deleted')
    await flushPromises()

    expect(tabs(wrapper)).toHaveLength(0)
    expect(endpointList(wrapper).exists()).toBe(false)
    expect(oauth(wrapper).isVisible()).toBe(true)
  })

  test('hides endpoints in a workspace the user has left', async () => {
    const wrapper = await mount({
      endpoints: [{ ...endpoint, workspace_id: 99 }],
    })

    expect(tabs(wrapper)).toHaveLength(0)
    expect(endpointList(wrapper).exists()).toBe(false)
  })

  test('shows an error with a retry when OAuth fails and there are no endpoints', async () => {
    await seedWorkspaces(testApp.store, [{ id: 1, name: 'Workspace' }])
    testApp.dontFailOnErrorResponses()
    testApp.mock.onGet('/mcp/oauth/connections/').replyOnce(500, {})
    testApp.mock.onGet('/mcp/oauth/connections/').reply(200, {
      mcp_url: 'https://api.example.com/mcp',
      connections: [],
    })
    testApp.mock.onGet('/mcp/endpoints/').reply(200, [])
    const wrapper = await testApp.mount(McpEndpointSettings)
    await flushPromises()

    const failed = wrapper.find('[data-test="mcp-oauth-load-failed"]')
    expect(failed.exists()).toBe(true)
    expect(oauth(wrapper).exists()).toBe(false)

    await failed.find('button').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="mcp-oauth-load-failed"]').exists()).toBe(
      false
    )
    expect(oauth(wrapper).isVisible()).toBe(true)
  })

  test('opens the endpoints tab when the OAuth connections fail to load', async () => {
    const wrapper = await mount({ endpoints: [endpoint], oauthStatus: 500 })

    expect(endpointList(wrapper).isVisible()).toBe(true)
    expect(wrapper.find('.loading').exists()).toBe(false)
  })
})
