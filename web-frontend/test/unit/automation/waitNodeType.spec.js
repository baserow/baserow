import { CoreWaitActionNodeType } from '@baserow/modules/automation/nodeTypes'
import { CoreWaitServiceType } from '@baserow/modules/integrations/core/serviceTypes'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('CoreWaitActionNodeType', () => {
  const englishAliases = 'delay, sleep, pause, timer'
  const makeNodeType = ({ serviceType = {} } = {}) =>
    new CoreWaitActionNodeType({
      app: {
        $i18n: {
          t: (key) => (key === 'nodeType.waitAliases' ? englishAliases : key),
        },
        $registry: { get: () => serviceType },
      },
    })

  test('getType is wait', () => {
    expect(CoreWaitActionNodeType.getType()).toBe('wait')
  })

  test('is a workflow action with an output, not a utility node', () => {
    const nodeType = makeNodeType()
    expect(nodeType.isWorkflowAction).toBe(true)
    expect(nodeType.isUtilityNode).toBeUndefined()
  })

  test('name comes from the i18n label', () => {
    expect(makeNodeType().name).toBe('nodeType.waitNodeLabel')
  })

  test('aliases are the terms of the locale string', () => {
    expect(makeNodeType().aliases).toEqual(['delay', 'sleep', 'pause', 'timer'])
  })

  test('description comes from the service type', () => {
    const nodeType = makeNodeType({
      serviceType: { description: 'Pauses the workflow' },
    })
    expect(nodeType.description).toBe('Pauses the workflow')
  })

  describe('registration', () => {
    let testApp = null

    beforeEach(() => {
      testApp = new TestApp()
    })

    afterEach(async () => {
      await testApp.afterEach()
    })

    test('the wait node type is registered', () => {
      const nodeType = testApp.getRegistry().get('node', 'wait')
      expect(nodeType.constructor.getType()).toBe('wait')
    })

    test('the wait node type resolves the registered wait service type', () => {
      const nodeType = testApp.getRegistry().get('node', 'wait')
      const serviceType = testApp.getRegistry().get('service', 'wait')
      expect(serviceType.constructor.getType()).toBe(
        CoreWaitServiceType.getType()
      )
      expect(nodeType.serviceType).toBe(serviceType)
    })
  })

  describe('default label', () => {
    let testApp = null
    const automation = { id: 1, workflows: [{ id: 2, nodes: [] }] }

    // The real registry and store, so that formulas are parsed with the
    // runtime functions, and an i18n that echoes the key, its parameters and
    // the plural count.
    const makeLabelNodeType = () =>
      new CoreWaitActionNodeType({
        app: {
          $registry: testApp.getRegistry(),
          $store: testApp.getStore(),
          $i18n: {
            t: (key, params, plural) =>
              (params ? `${key}:${JSON.stringify(params)}` : key) +
              (plural === undefined ? '' : `#${plural}`),
          },
        },
      })

    const makeNode = (service) => ({ id: 3, workflow: 2, label: '', service })

    const defaultLabel = (service) =>
      makeLabelNodeType().getDefaultLabel({
        automation,
        node: makeNode(service),
      })

    beforeEach(() => {
      testApp = new TestApp()
    })

    afterEach(async () => {
      vi.restoreAllMocks()
      await testApp.afterEach()
    })

    test('a number of seconds is named after it', () => {
      expect(defaultLabel({ seconds: { formula: "'60'" } })).toBe(
        'nodeType.waitSecondsLabel:{"seconds":"60"}#2'
      )
    })

    test('a single second is named in the singular', () => {
      expect(
        defaultLabel({ mode: 'duration', seconds: { formula: "'1'" } })
      ).toBe('nodeType.waitSecondsLabel:{"seconds":"1"}#1')
    })

    test('a typed date and time is named after it', () => {
      expect(
        defaultLabel({
          mode: 'until',
          seconds: { formula: "'60'" },
          until: { formula: "'2026-12-25 09:00'" },
        })
      ).toBe('nodeType.waitUntilLabel:{"target":"2026-12-25 09:00"}')
    })

    test('a data reference is named after its data', () => {
      const dataProvider = testApp
        .getRegistry()
        .get('automationDataProvider', 'previous_node')
      const getPathTitle = vi
        .spyOn(dataProvider, 'getPathTitle')
        .mockReturnValue('Booking date')

      expect(
        defaultLabel({
          mode: 'until',
          until: {
            formula: "concat(get('previous_node.1.field_4'), ' 09:00')",
          },
        })
      ).toBe('nodeType.waitUntilLabel:{"target":"Booking date 09:00"}')
      expect(getPathTitle).toHaveBeenCalledWith(
        {
          automation,
          workflow: automation.workflows[0],
          node: expect.objectContaining({ id: 3 }),
        },
        ['previous_node', '1', 'field_4']
      )
    })

    test('a data reference whose provider is unknown is named after its last part', () => {
      expect(
        defaultLabel({
          mode: 'until',
          until: { formula: "concat(get('unknown.1.field_4'), ' 09:00')" },
        })
      ).toBe('nodeType.waitUntilLabel:{"target":"field_4 09:00"}')
    })

    // A workflow that starts with a node returning a "Booking date", followed
    // by unnamed wait nodes that each wait until the given formula.
    const makeWaitChain = (waitCount, formula) => {
      const nodes = [
        {
          id: 1,
          workflow: 2,
          type: 'http_request',
          label: 'Fetch',
          service: {
            schema: {
              type: 'object',
              properties: {
                booking_date: { type: 'string', title: 'Booking date' },
              },
            },
          },
        },
        ...Array.from({ length: waitCount }, (_, index) => ({
          id: index + 2,
          workflow: 2,
          type: 'wait',
          label: '',
          service: {
            mode: 'until',
            until: { formula, mode: 'simple' },
            schema: {
              type: 'object',
              properties: {
                wait_until: { type: 'string', title: 'Wait until' },
              },
            },
          },
        })),
      ]
      const graph = { 0: 1 }
      nodes.forEach((node, index) => {
        const next = nodes[index + 1]
        graph[node.id] = next ? { next: { '': [next.id] } } : {}
      })
      const workflow = {
        id: 2,
        nodes,
        nodeMap: Object.fromEntries(nodes.map((node) => [`${node.id}`, node])),
        graph,
      }
      return { automation: { id: 1, workflows: [workflow] }, nodes }
    }

    test('a data reference is looked up once, however many unnamed wait nodes come before', () => {
      const { automation, nodes } = makeWaitChain(
        12,
        "get('previous_node.1.booking_date')"
      )
      const getDataSchema = vi.spyOn(
        testApp.getRegistry().get('automationDataProvider', 'previous_node'),
        'getDataSchema'
      )

      expect(
        makeLabelNodeType().getDefaultLabel({ automation, node: nodes.at(-1) })
      ).toBe('nodeType.waitUntilLabel:{"target":"Booking date"}')
      expect(getDataSchema).toHaveBeenCalledTimes(1)
    })

    test('a data reference is still looked up after one that could not be', () => {
      const { automation, nodes } = makeWaitChain(
        2,
        "concat(get('unknown.1.field_4'), ' ', get('previous_node.1.booking_date'))"
      )

      expect(
        makeLabelNodeType().getDefaultLabel({ automation, node: nodes.at(-1) })
      ).toBe('nodeType.waitUntilLabel:{"target":"field_4 Booking date"}')
    })

    test.each([
      ['duration', 'nodeType.waitDurationGenericLabel'],
      ['until', 'nodeType.waitUntilGenericLabel'],
    ])(
      'an advanced formula in %s mode gets the generic name',
      (mode, label) => {
        const formula = { formula: "concat('1', '0')", mode: 'advanced' }
        expect(defaultLabel({ mode, seconds: formula, until: formula })).toBe(
          label
        )
      }
    )

    test.each([
      ['no service', undefined],
      ['no formula', { mode: 'duration', seconds: { formula: '' } }],
      ['no date formula', { mode: 'until', seconds: { formula: "'60'" } }],
    ])('a node with %s is named after the node type', (_, service) => {
      expect(defaultLabel(service)).toBe('nodeType.waitNodeLabel')
    })

    test('a label the user typed wins', () => {
      expect(
        makeLabelNodeType().getLabel({
          automation,
          node: { ...makeNode({ seconds: { formula: "'60'" } }), label: 'Nap' },
        })
      ).toBe('Nap')
    })
  })
})
