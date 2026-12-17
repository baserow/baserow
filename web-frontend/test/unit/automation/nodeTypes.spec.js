import {
  NodeType,
  CoreRouterActionNodeType,
  CoreInboundEmailTriggerNodeType,
  CoreIteratorActionNodeType,
  CoreGotoActionNodeType,
} from '@baserow/modules/automation/nodeTypes'
import { ServiceType } from '@baserow/modules/core/serviceTypes'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('NodeType.getHistoryLabel', () => {
  class TestNodeType extends NodeType {
    static getType() {
      return 'test'
    }

    get name() {
      return 'Test node'
    }
  }

  test('uses the label the designer gave the node', () => {
    const nodeType = new TestNodeType({ app: {} })
    expect(
      nodeType.getHistoryLabel({ nodeHistory: { node_label: 'My node' } })
    ).toBe('My node')
  })

  test('falls back to the node type name when the node has no label', () => {
    const nodeType = new TestNodeType({ app: {} })
    expect(nodeType.getHistoryLabel({ nodeHistory: { node_label: '' } })).toBe(
      'Test node'
    )
  })
})

describe('NodeType service validation context', () => {
  test('forwards the workspace and application to the service type', () => {
    const service = { id: 1 }
    const workspace = { id: 2 }
    const application = { id: 3 }
    const serviceType = {
      isDeactivatedReason: vi.fn(() => null),
      isInError: vi.fn(() => true),
      getErrorMessage: vi.fn(() => 'Unavailable model'),
    }

    class ContextAwareNodeType extends NodeType {
      static getType() {
        return 'context-aware'
      }

      get serviceType() {
        return serviceType
      }
    }

    const nodeType = new ContextAwareNodeType({ app: {} })

    expect(nodeType.isInError({ service, workspace, application })).toBe(true)
    expect(nodeType.getErrorMessage({ service, workspace, application })).toBe(
      'Unavailable model'
    )
    expect(serviceType.isInError).toHaveBeenCalledWith({
      service,
      workspace,
      application,
    })
    expect(serviceType.getErrorMessage).toHaveBeenCalledWith({
      service,
      workspace,
      application,
    })
  })
})

describe('CoreRouterActionNodeType.getHistoryLabel', () => {
  const makeApp = () => ({
    $i18n: {
      t: (key, values) => (values ? `${key}:${JSON.stringify(values)}` : key),
    },
    $registry: { get: () => ({ name: 'Router' }) },
  })

  test('appends the branch that was taken', () => {
    const nodeType = new CoreRouterActionNodeType({ app: makeApp() })
    expect(
      nodeType.getHistoryLabel({
        nodeHistory: { node_label: 'My router', edge_label: 'Yes' },
      })
    ).toBe('nodeType.routerHistoryLabel:{"label":"My router","edge":"Yes"}')
  })

  test('appends the fallback edge label when no branch was recorded', () => {
    const nodeType = new CoreRouterActionNodeType({ app: makeApp() })
    expect(
      nodeType.getHistoryLabel({
        nodeHistory: { node_label: 'My router', edge_label: '' },
      })
    ).toBe(
      'nodeType.routerHistoryLabel:{"label":"My router","edge":"nodeType.defaultEdgeLabelFallback"}'
    )
  })

  test('falls back to the node type name when the node has no label', () => {
    const nodeType = new CoreRouterActionNodeType({ app: makeApp() })
    expect(
      nodeType.getHistoryLabel({
        nodeHistory: { node_label: '', edge_label: 'Yes' },
      })
    ).toBe('nodeType.routerHistoryLabel:{"label":"Router","edge":"Yes"}')
  })
})

describe('Automation node types', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('orders workflow action nodes in the add node menu', () => {
    const nodeTypes = testApp
      .getRegistry()
      .getOrderedList('node')
      .filter((nodeType) => nodeType.isWorkflowAction)
      .map((type) => type.getType())

    expect(nodeTypes).toEqual([
      'local_baserow_create_row',
      'local_baserow_create_rows',
      'local_baserow_update_row',
      'local_baserow_update_rows',
      'local_baserow_delete_row',
      'local_baserow_get_row',
      'local_baserow_list_rows',
      'local_baserow_semantic_search',
      'local_baserow_aggregate_rows',
      'start_workflow',
      'http_request',
      'smtp_email',
      'code',
      'response',
      'ai_agent',
      'router',
      'iterator',
      'csv_file_reader',
      'xls_file_reader',
      'goto',
      'wait',
      'slack_write_message',
      'microsoft_teams_write_message',
      'google_gmail_send_email',
      'google_docs_create_document',
      'google_docs_read_document',
      'google_docs_append_text',
      'google_docs_replace_text',
      'google_docs_create_from_template',
      'google_drive_list_files',
      'google_drive_get_file',
      'google_drive_download_file',
      'google_drive_export_file',
      'google_drive_upload_file',
      'google_drive_copy_file',
      'google_drive_create_folder',
    ])
  })

  test('groups HTTP trigger and request nodes under HTTP', () => {
    const registry = testApp.getRegistry()

    expect(
      ['http_trigger', 'http_request'].map(
        (type) => registry.get('node', type).group.id
      )
    ).toEqual(['http', 'http'])
  })

  test('groups file reader nodes under Files', () => {
    const registry = testApp.getRegistry()

    expect(
      ['csv_file_reader', 'xls_file_reader'].map(
        (type) => registry.get('node', type).group.id
      )
    ).toEqual(['files', 'files'])
  })

  test('groups workflow nodes under Workflow', () => {
    const registry = testApp.getRegistry()

    expect(
      ['start_workflow', 'response', 'iterator', 'router', 'goto'].map(
        (type) => registry.get('node', type).group.id
      )
    ).toEqual(['workflow', 'workflow', 'workflow', 'workflow', 'workflow'])
  })

  test('exposes search aliases for the Iterator and Go to nodes', () => {
    const registry = testApp.getRegistry()

    // The i18n mock returns the key, so this pins the locale keys the two
    // node types read their alias lists from; other nodes have none.
    expect(
      Object.fromEntries(
        ['iterator', 'goto', 'router', 'local_baserow_create_row'].map(
          (type) => [type, registry.get('node', type).aliases]
        )
      )
    ).toEqual({
      iterator: ['nodeType.iteratorAliases'],
      goto: ['nodeType.gotoAliases'],
      router: [],
      local_baserow_create_row: [],
    })
  })

  test('uses service-specific icons and images for workflow action nodes', () => {
    const registry = testApp.getRegistry()
    const createRow = registry.get('node', 'local_baserow_create_row')
    const updateRow = registry.get('node', 'local_baserow_update_row')
    const aiAgent = registry.get('node', 'ai_agent')
    const smtp = registry.get('node', 'smtp_email')
    const slack = registry.get('node', 'slack_write_message')

    expect([createRow.iconClass, updateRow.iconClass]).toEqual([
      'iconoir-plus',
      'iconoir-edit-pencil',
    ])
    expect([createRow.iconColor, updateRow.iconColor]).toEqual([
      'darker-blue',
      'darker-blue',
    ])
    expect([createRow.image, updateRow.image]).toEqual([undefined, undefined])
    expect(aiAgent.iconColor).toBe('muted-blue')
    expect(smtp.iconColor).toBe('muted-red')
    expect(slack.iconClass).toBeNull()
    expect(slack.iconColor).toBe('darker-pink')
    expect(slack.image).toBe(registry.get('integration', 'slack_bot').image)
  })

  test('only action nodes that can benefit from a retry have an error policy', () => {
    const withoutErrorPolicy = testApp
      .getRegistry()
      .getOrderedList('node')
      .filter((nodeType) => !nodeType.hasErrorPolicy)
      .map((nodeType) => nodeType.getType())

    // Triggers never fail during a run. The other nodes only fail on values
    // computed from earlier nodes' data, which a retry evaluates the same way.
    expect(withoutErrorPolicy).toEqual(
      expect.arrayContaining([
        'http_trigger',
        'wait',
        'iterator',
        'router',
        'goto',
        'response',
      ])
    )
    expect(withoutErrorPolicy).not.toContain('http_request')
    expect(withoutErrorPolicy).not.toContain('local_baserow_create_row')
  })
})

describe('NodeType.isEnabled', () => {
  class TestNodeType extends NodeType {
    static getType() {
      return 'test'
    }
  }

  test('node types are enabled by default', () => {
    expect(new TestNodeType({ app: {} }).isEnabled()).toBe(true)
  })

  test('the email trigger follows the instance settings flag', () => {
    const makeType = (settings) =>
      new CoreInboundEmailTriggerNodeType({
        app: { $store: { getters: { 'settings/get': settings } } },
      })

    expect(makeType({ inbound_email_enabled: true }).isEnabled()).toBe(true)
    expect(makeType({ inbound_email_enabled: false }).isEnabled()).toBe(false)
    // Settings not loaded yet, or an older backend without the flag.
    expect(makeType({}).isEnabled()).toBe(false)
    expect(makeType(null).isEnabled()).toBe(false)
  })
})

describe('NodeType.aliases', () => {
  const makeApp = (translations = {}) => ({
    $i18n: { t: (key) => translations[key] ?? key },
  })

  test('service types have no aliases by default', () => {
    expect(new ServiceType({ app: {} }).aliases).toEqual([])
  })

  test('node types take their aliases from their service type', () => {
    class AliasedNodeType extends NodeType {
      static getType() {
        return 'aliased'
      }

      get serviceType() {
        return { aliases: ['jump'] }
      }
    }

    expect(new AliasedNodeType({ app: {} }).aliases).toEqual(['jump'])
  })

  test('the Iterator and Go to nodes parse one translatable alias string', () => {
    const app = makeApp({
      'nodeType.iteratorAliases': 'loop, for loop, repeat',
      'nodeType.gotoAliases': 'while loop,retry',
    })

    expect(new CoreIteratorActionNodeType({ app }).aliases).toEqual([
      'loop',
      'for loop',
      'repeat',
    ])
    expect(new CoreGotoActionNodeType({ app }).aliases).toEqual([
      'while loop',
      'retry',
    ])
  })
})
