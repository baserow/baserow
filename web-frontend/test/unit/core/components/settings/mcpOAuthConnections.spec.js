import flushPromises from 'flush-promises'
import { useRuntimeConfig } from '#imports'
import { TestApp } from '@baserow/test/helpers/testApp'
import McpOAuthConnections from '@baserow/modules/core/components/settings/McpOAuthConnections.vue'

describe('McpOAuthConnections', () => {
  let testApp = null
  let publicConfig = null

  const mcpUrl = 'https://api.example.com/mcp'
  const connections = [
    {
      id: 11,
      client_name: 'claude',
      verified: true,
      verified_host: 'claude.ai',
      workspace_id: 1,
      workspace_name: 'Sales',
      allowed_tools: ['list_tables', 'list_rows'],
      tool_count: 2,
      created: '2026-10-06T10:00:00Z',
    },
    {
      id: 12,
      client_name: 'Local client',
      verified: false,
      verified_host: null,
      workspace_id: 2,
      workspace_name: 'Ops',
      allowed_tools: ['list_tables'],
      tool_count: 1,
      created: '2026-10-05T10:00:00Z',
    },
  ]

  const tools = [
    {
      name: 'list_tables',
      title: 'List tables',
      read_only: true,
      destructive: false,
      group: 'database_read',
    },
    {
      name: 'list_rows',
      title: 'List rows',
      read_only: true,
      destructive: false,
      group: 'database_read',
    },
    {
      name: 'create_rows',
      title: 'Create rows',
      read_only: false,
      destructive: false,
      group: 'database_edit',
    },
    {
      name: 'delete_rows',
      title: 'Delete rows',
      read_only: false,
      destructive: true,
      group: 'database_delete',
    },
  ]
  const groups = [
    {
      type: 'database_read',
      title: 'Read',
      area: 'database',
      read_only_preset: true,
    },
    {
      type: 'database_edit',
      title: 'Edit',
      area: 'database',
      read_only_preset: false,
    },
    {
      type: 'database_delete',
      title: 'Delete',
      area: 'database',
      read_only_preset: false,
    },
  ]
  const enabled = { mcp_url: mcpUrl, tools, groups }

  beforeEach(() => {
    testApp = new TestApp()
    publicConfig = useRuntimeConfig().public
    publicConfig.baserowMcpChatgptPluginUrl = ''
    publicConfig.baserowMcpClaudePluginUrl = ''
  })

  afterEach(async () => {
    publicConfig.baserowMcpChatgptPluginUrl = ''
    publicConfig.baserowMcpClaudePluginUrl = ''
    await testApp.afterEach()
  })

  async function mount(data) {
    testApp.mock.onGet('/mcp/oauth/connections/').reply(200, data)
    const wrapper = await testApp.mount(McpOAuthConnections)
    await flushPromises()
    return wrapper
  }

  test('shows the URL, the setup docs link and the client tabs', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections: [],
    })
    expect(wrapper.emitted('loaded')).toEqual([[true]])
    expect(wrapper.find('[data-test="mcp-oauth-url"]').text()).toBe(mcpUrl)
    const docs = wrapper.find('[data-test="mcp-oauth-setup-docs"]')
    expect(docs.attributes('href')).toBe(
      'https://baserow.io/user-docs/mcp-server'
    )
    expect(docs.attributes('target')).toBe('_blank')
    const tabs = wrapper.findAll('.tabs__link').map((tab) => tab.text())
    expect(tabs).toEqual([
      'ChatGPT',
      'Claude',
      'Claude Code',
      'Cursor',
      'VS Code',
      'mcpOAuthConnections.otherApps',
    ])
    await wrapper.findAll('.tabs__link')[2].trigger('click')
    expect(
      wrapper.find('[data-test="mcp-oauth-claude-code-plugin"]').text()
    ).toContain('/plugin install baserow@baserow')
    expect(wrapper.text()).toContain(
      `claude mcp add --transport http baserow ${mcpUrl}`
    )
    expect(wrapper.find('[data-test="mcp-oauth-empty"]').exists()).toBe(true)
  })

  test('opens on the ChatGPT setup steps', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections: [],
    })
    expect(wrapper.find('[data-test="mcp-oauth-chatgpt"]').exists()).toBe(true)
  })

  test('offers the ChatGPT plugin only when its link is set', async () => {
    const selector = '[data-test="mcp-oauth-chatgpt-install"]'
    const without = await mount({ mcp_url: mcpUrl, connections: [] })
    expect(without.find(selector).exists()).toBe(false)

    publicConfig.baserowMcpChatgptPluginUrl = 'https://chatgpt.com/plugins/x'
    const withPlugin = await mount({ mcp_url: mcpUrl, connections: [] })
    expect(withPlugin.find(selector).attributes('href')).toBe(
      'https://chatgpt.com/plugins/x'
    )
    expect(withPlugin.find('[data-test="mcp-oauth-chatgpt"]').text()).toBe(
      'mcpOAuthConnections.chatGptInstructions'
    )
  })

  test('opens the Claude plugin instead of the connector form when its link is set', async () => {
    publicConfig.baserowMcpClaudePluginUrl = 'https://claude.ai/plugins/id/x'
    const wrapper = await mount({ mcp_url: mcpUrl, connections: [] })
    await wrapper.findAll('.tabs__link')[1].trigger('click')
    expect(
      wrapper.find('[data-test="mcp-oauth-claude-install"]').attributes('href')
    ).toBe('https://claude.ai/plugins/id/x')
    expect(wrapper.find('[data-test="mcp-oauth-claude"]').text()).toBe(
      'mcpOAuthConnections.claudePluginInstructions'
    )
  })

  test.each([
    [mcpUrl, mcpUrl],
    ['https://例子.test/mcp', 'https://xn--fsqu00a.test/mcp'],
  ])('builds the Claude install link for %s', async (url, connectorUrl) => {
    const wrapper = await mount({ mcp_url: url, connections: [] })
    await wrapper.findAll('.tabs__link')[1].trigger('click')
    const link = new URL(
      wrapper.find('[data-test="mcp-oauth-claude-install"]').attributes('href')
    )
    expect(link.origin + link.pathname).toBe(
      'https://claude.ai/customize/connectors'
    )
    expect(Object.fromEntries(link.searchParams)).toEqual({
      modal: 'add-custom-connector',
      connectorName: 'Baserow',
      connectorUrl,
    })
  })

  test('asks for HTTPS instead of the ChatGPT and Claude steps on a plain HTTP instance', async () => {
    publicConfig.baserowMcpChatgptPluginUrl = 'https://chatgpt.com/plugins/x'
    publicConfig.baserowMcpClaudePluginUrl = 'https://claude.ai/plugins/id/x'
    const wrapper = await mount({
      mcp_url: 'http://localhost:8000/mcp',
      connections: [],
    })
    expect(wrapper.find('[data-test="mcp-oauth-chatgpt"]').text()).toBe(
      'mcpOAuthConnections.chatGptNeedsHttps'
    )
    expect(
      wrapper.find('[data-test="mcp-oauth-chatgpt-install"]').exists()
    ).toBe(false)

    await wrapper.findAll('.tabs__link')[1].trigger('click')
    expect(wrapper.find('[data-test="mcp-oauth-claude"]').text()).toBe(
      'mcpOAuthConnections.claudeNeedsHttps'
    )
    expect(
      wrapper.find('[data-test="mcp-oauth-claude-install"]').exists()
    ).toBe(false)
  })

  test('builds the Cursor and VS Code install links from the instance URL', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections: [],
    })
    const tabLinks = wrapper.findAll('.tabs__link')

    await tabLinks[3].trigger('click')
    const cursor = new URL(
      wrapper.find('[data-test="mcp-oauth-cursor-install"]').attributes('href')
    )
    expect(cursor.origin + cursor.pathname).toBe(
      'https://cursor.com/install-mcp'
    )
    expect(cursor.searchParams.get('name')).toBe('baserow')
    expect(JSON.parse(atob(cursor.searchParams.get('config')))).toEqual({
      url: mcpUrl,
    })

    await tabLinks[4].trigger('click')
    const vsCode = new URL(
      wrapper.find('[data-test="mcp-oauth-vscode-install"]').attributes('href')
    )
    expect(vsCode.origin + vsCode.pathname).toBe(
      'https://vscode.dev/redirect/mcp/install'
    )
    expect(JSON.parse(vsCode.searchParams.get('config'))).toEqual({
      type: 'http',
      url: mcpUrl,
    })
  })

  test('install links and config fallbacks work with a non-Latin URL', async () => {
    const unicodeUrl = 'https://例子.test/mcp'
    const wrapper = await mount({
      mcp_url: unicodeUrl,
      connections: [],
    })
    const tabLinks = wrapper.findAll('.tabs__link')

    await tabLinks[3].trigger('click')
    const cursor = new URL(
      wrapper.find('[data-test="mcp-oauth-cursor-install"]').attributes('href')
    )
    expect(JSON.parse(atob(cursor.searchParams.get('config')))).toEqual({
      url: 'https://xn--fsqu00a.test/mcp',
    })
    expect(wrapper.text()).toContain(`"url": "${unicodeUrl}"`)

    await tabLinks[4].trigger('click')
    const vsCode = new URL(
      wrapper.find('[data-test="mcp-oauth-vscode-install"]').attributes('href')
    )
    expect(JSON.parse(vsCode.searchParams.get('config'))).toEqual({
      type: 'http',
      url: 'https://xn--fsqu00a.test/mcp',
    })
  })

  test('lists connections with badge, workspace and tool count', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections,
    })
    const first = wrapper.find('[data-test="mcp-oauth-connection-11"]')
    const second = wrapper.find('[data-test="mcp-oauth-connection-12"]')
    expect(first.find('.mcp-oauth-connections__avatar').text()).toBe('C')
    expect(first.text()).toContain('claude')
    expect(first.text()).toContain('Sales')
    // The test i18n returns message keys.
    expect(first.text()).toContain('mcpOAuthConnections.tools')
    const badge = first.find('[data-test="mcp-oauth-published"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toBe('mcpOAuthConnections.publishedBy')
    expect(badge.classes()).toContain('badge--neutral')
    expect(second.text()).toContain('Ops')
    expect(second.find('[data-test="mcp-oauth-published"]').exists()).toBe(
      false
    )
    expect(wrapper.find('[data-test="mcp-oauth-empty"]').exists()).toBe(false)
  })

  test('marks a connection whose sign-in expired', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections: [{ ...connections[0], expired: true }, connections[1]],
    })
    const expired = (id) =>
      wrapper.find(
        `[data-test="mcp-oauth-connection-${id}"] [data-test="mcp-oauth-expired"]`
      )
    expect(expired(11).text()).toBe('mcpOAuthConnections.expired')
    expect(expired(11).classes()).toContain('badge--yellow')
    expect(expired(12).exists()).toBe(false)
  })

  test('disconnect asks once, then deletes and removes the row', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections,
    })
    testApp.mock.onDelete('/mcp/oauth/connections/11/').reply(204)
    const row = () => wrapper.find('[data-test="mcp-oauth-connection-11"]')
    const button = () => row().find('[data-test="mcp-oauth-disconnect"]')

    await button().trigger('click')
    await flushPromises()
    expect(testApp.mock.history.delete.length).toBe(0)
    expect(button().text()).toBe('mcpOAuthConnections.confirmDisconnect')

    await button().trigger('click')
    await flushPromises()
    expect(testApp.mock.history.delete.map((r) => r.url)).toEqual([
      '/mcp/oauth/connections/11/',
    ])
    expect(row().exists()).toBe(false)
    expect(wrapper.find('[data-test="mcp-oauth-connection-12"]').exists()).toBe(
      true
    )
  })

  test('uses only its own block elements', async () => {
    const wrapper = await mount({
      mcp_url: mcpUrl,
      connections: [],
    })
    expect(wrapper.find('[class*="mcp-endpoint__"]').exists()).toBe(false)
    expect(wrapper.find('.mcp-oauth-connections__url-box').text()).toContain(
      '/mcp'
    )
  })

  // The test i18n drops message params; this `$t` keeps them in the text.
  const withParams = {
    global: {
      mocks: {
        $t: (key, params) =>
          params ? `${key} ${JSON.stringify(params)}` : key,
      },
    },
  }

  test('hints at the tools a connection could use but has off', async () => {
    testApp.mock
      .onGet('/mcp/oauth/connections/')
      .reply(200, { ...enabled, connections })
    const wrapper = await testApp.mount(McpOAuthConnections, withParams)
    await flushPromises()
    const hint = (id) =>
      wrapper.find(
        `[data-test="mcp-oauth-connection-${id}"] [data-test="mcp-oauth-tools-off"]`
      )
    // 11 has 2 of 4 on, 12 has 1.
    expect(hint(11).text()).toContain('"count":2')
    expect(hint(12).text()).toContain('"count":3')
    testApp.mock.resetHandlers()
  })

  test('no hint when every tool is on', async () => {
    const wrapper = await mount({
      ...enabled,
      connections: [
        {
          ...connections[0],
          allowed_tools: [
            'list_tables',
            'list_rows',
            'create_rows',
            'delete_rows',
          ],
        },
      ],
    })
    expect(wrapper.find('[data-test="mcp-oauth-tools-off"]').exists()).toBe(
      false
    )
  })

  test('edit tools saves the picked names and updates the row', async () => {
    const wrapper = await mount({ ...enabled, connections })
    testApp.mock
      .onPatch('/mcp/oauth/connections/11/', {
        allowed_tools: ['list_tables', 'list_rows', 'create_rows'],
      })
      .reply(200, {
        ...connections[0],
        allowed_tools: ['list_tables', 'list_rows', 'create_rows'],
        tool_count: 3,
      })
    await wrapper
      .find(
        '[data-test="mcp-oauth-connection-11"] [data-test="mcp-oauth-edit-tools"]'
      )
      .trigger('click')
    await flushPromises()
    const box = (name) =>
      document.querySelector(`[data-test="mcp-tool-picker-tool-${name}"] input`)
    expect(box('list_tables').checked).toBe(true)
    expect(box('create_rows').checked).toBe(false)
    box('create_rows').click()
    await flushPromises()
    document.querySelector('[data-test="mcp-oauth-save-tools"]').click()
    await flushPromises()
    expect(testApp.mock.history.patch.map((r) => JSON.parse(r.data))).toEqual([
      { allowed_tools: ['list_tables', 'list_rows', 'create_rows'] },
    ])
    expect(
      document.querySelector('[data-test="mcp-oauth-save-tools"]')
    ).toBeNull()
    expect(
      wrapper.vm.connections.find((c) => c.id === 11).allowed_tools
    ).toEqual(['list_tables', 'list_rows', 'create_rows'])
  })

  test('save is disabled with no tool picked', async () => {
    const wrapper = await mount({ ...enabled, connections })
    await wrapper
      .find(
        '[data-test="mcp-oauth-connection-11"] [data-test="mcp-oauth-edit-tools"]'
      )
      .trigger('click')
    await flushPromises()
    document.querySelector('[data-test="mcp-tool-picker-none"]').click()
    await flushPromises()
    expect(
      document.querySelector('[data-test="mcp-oauth-save-tools"]').disabled
    ).toBe(true)
  })

  async function openEditTools(wrapper, id) {
    await wrapper
      .find(
        `[data-test="mcp-oauth-connection-${id}"] [data-test="mcp-oauth-edit-tools"]`
      )
      .trigger('click')
    await flushPromises()
  }

  const saveButton = () =>
    document.querySelector('[data-test="mcp-oauth-save-tools"]')

  test('a slow save does not close the modal of another app', async () => {
    const wrapper = await mount({ ...enabled, connections })
    let respond = null
    testApp.mock
      .onPatch('/mcp/oauth/connections/11/')
      .reply(() => new Promise((resolve) => (respond = resolve)))
    await openEditTools(wrapper, 11)
    saveButton().click()
    await flushPromises()
    const previousModal = saveButton().closest('.modal__wrapper')
    previousModal.querySelector('.modal__close').click()
    // Modal.hide defers removal with a timer. Finish closing before opening the
    // other connection, as flushPromises alone does not wait for that timer.
    await vi.waitFor(() => expect(previousModal.isConnected).toBe(false))
    await openEditTools(wrapper, 12)
    expect(saveButton().disabled).toBe(false)

    respond([200, connections[0]])
    await flushPromises()
    expect(saveButton()).not.toBeNull()
    expect(saveButton().disabled).toBe(false)
  })
})
