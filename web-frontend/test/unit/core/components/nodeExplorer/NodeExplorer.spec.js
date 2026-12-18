import { vi } from 'vitest'
import { nextTick } from 'vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import NodeExplorer from '@baserow/modules/core/components/nodeExplorer/NodeExplorer.vue'

const FormulaInputFieldStub = {
  props: { value: { type: String, default: '' } },
  template: '<code class="formula-input-field-stub">{{ value }}</code>',
}

const nodesHierarchy = [
  {
    name: 'Data',
    type: 'data',
    nodes: [
      {
        name: 'Data source',
        identifier: 'data_source',
        type: 'object',
        nodes: [
          {
            name: 'Projects',
            identifier: 'projects',
            type: 'object',
            nodes: [{ name: 'Name', identifier: 'field_1', type: 'string' }],
          },
        ],
      },
    ],
  },
  {
    name: 'Functions',
    type: 'function',
    nodes: [
      {
        name: 'Text',
        identifier: null,
        nodes: [
          { name: 'concat', type: 'function', identifier: null },
          { name: 'upper', type: 'function', identifier: null },
        ],
      },
    ],
  },
  {
    name: 'Operators',
    type: 'operator',
    nodes: [
      {
        name: 'Comparison',
        identifier: null,
        nodes: [
          {
            name: 'less_than',
            type: 'operator',
            identifier: null,
            signature: { operator: '<' },
          },
        ],
      },
    ],
  },
]

describe('NodeExplorer', () => {
  let testApp = null
  let scrollIntoView = null

  beforeEach(() => {
    testApp = new TestApp()
    scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    // jsdom doesn't lay out, so make every row count as visible.
    vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}])
  })

  afterEach(async () => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    delete Element.prototype.scrollIntoView
    await testApp.afterEach()
  })

  async function mountExplorer(props = {}) {
    const wrapper = await testApp.mount(NodeExplorer, {
      props: { nodesHierarchy, ...props },
      global: {
        provide: { nodesHierarchy: [] },
        stubs: { FormulaInputField: FormulaInputFieldStub },
      },
    })
    await settle()
    return wrapper
  }

  async function settle() {
    for (let i = 0; i < 3; i++) {
      await nextTick()
    }
  }

  function activeTabTitle(wrapper) {
    return wrapper.find('.tabs__item--active').text()
  }

  function scrolledPath() {
    return scrollIntoView.mock.contexts.at(-1)?.dataset.nodePath
  }

  function visiblePaths(wrapper) {
    return wrapper
      .findAll('[data-node-path]')
      .map((row) => row.attributes('data-node-path'))
  }

  async function search(wrapper, query) {
    await wrapper.get('.select__search-input').setValue(query)
    await vi.advanceTimersByTimeAsync(300)
  }

  function largeForm(getValue) {
    return {
      name: 'Data',
      type: 'data',
      getValue,
      nodes: [
        {
          name: 'Form',
          nodes: Array.from({ length: 500 }, (_, i) => ({
            name: 'Name',
            identifier: `field_${i}`,
            type: 'string',
          })),
        },
      ],
    }
  }

  test('only reads and renders nearby fields when scrolling a large form', async () => {
    const getValue = vi.fn((path) => `Sample for ${path}`)
    const wrapper = await mountExplorer({
      nodesHierarchy: [largeForm(getValue)],
      nodeSelected: 'Form.field_250',
    })
    expect(visiblePaths(wrapper)).toContain('Form.field_0')
    expect(visiblePaths(wrapper).length).toBeLessThan(80)
    expect(getValue).not.toHaveBeenCalledWith('Form.field_250')

    const viewport = wrapper.get('.node-explorer-tab__scrollable')
    viewport.element.scrollTop = 6000
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper)).not.toContain('Form.field_0')
    const row = wrapper.get('[data-node-path="Form.field_250"]')
    expect(row.get('.node-explorer-content__value').text()).toBe(
      'Sample for Form.field_250'
    )
    expect(row.find('.node-explorer-content__selected-icon').exists()).toBe(
      true
    )
    await row.trigger('click')
    expect(wrapper.emitted('node-selected').at(-1)).toEqual([
      expect.objectContaining({ path: 'Form.field_250' }),
    ])
  })

  test('reveals an offscreen field after switching back to a large data tab', async () => {
    const wrapper = await mountExplorer({
      nodesHierarchy: [largeForm(), nodesHierarchy[1]],
      revealNode: { type: 'function', name: 'concat' },
    })
    expect(scrolledPath()).toBe('Text.concat')
    const path = 'Form.field_498'

    await wrapper.setProps({ revealNode: { type: 'data', path } })
    await settle()

    expect(scrolledPath()).toBe(path)
    expect(
      wrapper.get('.node-explorer-tab__scrollable').element.scrollTop
    ).toBeGreaterThan(0)
    expect(wrapper.get(`[data-node-path="${path}"]`).classes()).toContain(
      'node-explorer-content__content--revealed'
    )
  })

  test('retains expanded indexes across scrolling and starts a broad search at the first match', async () => {
    const sources = Array.from({ length: 120 }, (_, i) => ({
      name: 'Orders',
      identifier: String(i),
      type: 'array',
      node_type: 'object',
      nodes: [{ name: 'Buyer name', identifier: 'buyer' }],
    }))
    const wrapper = await mountExplorer({
      nodesHierarchy: [
        {
          name: 'Data',
          type: 'data',
          nodes: [{ name: 'Sources', nodes: sources }],
        },
      ],
    })
    vi.useFakeTimers()
    await wrapper.get('[data-node-path="Sources.0"]').trigger('click')
    await wrapper
      .get('.node-explorer-content__array-node-more')
      .trigger('click')
    await wrapper.get('[data-node-path="Sources.0.9"]').trigger('click')

    const viewport = wrapper.get('.node-explorer-tab__scrollable')
    viewport.element.scrollTop = 2100
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper)).not.toContain('Sources.0.9.buyer')
    viewport.element.scrollTop = 0
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper)).toContain('Sources.0.9.buyer')

    viewport.element.scrollTop = 2100
    await viewport.trigger('scroll')
    await search(wrapper, 'Buyer')
    expect(visiblePaths(wrapper).slice(0, 6)).toEqual([
      'Sources',
      'Sources.0',
      'Sources.0.*',
      'Sources.0.*.buyer',
      'Sources.0.0',
      'Sources.0.0.buyer',
    ])
    expect(visiblePaths(wrapper).length).toBeLessThan(80)
  })

  test('searches nested arrays once per schema and can reach the last index', async () => {
    let reads = 0
    let node = {
      name: 'Buyer',
      get identifier() {
        reads++
        return 'buyer'
      },
    }
    for (let i = 0; i < 6; i++) {
      node = {
        name: 'Orders',
        type: 'array',
        node_type: 'object',
        nodes: [node],
      }
    }
    const wrapper = await mountExplorer({
      nodesHierarchy: [
        {
          name: 'Data',
          type: 'data',
          nodes: [{ name: 'Sources', nodes: [node] }],
        },
      ],
    })
    vi.useFakeTimers()
    await search(wrapper, 'Buyer')
    expect(reads).toBeLessThan(50)
    const first = 'Sources' + '.Orders.*'.repeat(6) + '.buyer'
    const last = 'Sources' + '.Orders.2'.repeat(6) + '.buyer'
    expect(visiblePaths(wrapper)).toContain(first)
    // Expanding a batch inside a shared branch only changes that index.
    await wrapper
      .get('.node-explorer-content__array-node-more')
      .trigger('click')
    expect(visiblePaths(wrapper)).toContain(first.replace('*.buyer', '9.buyer'))
    const viewport = wrapper.get('.node-explorer-tab__scrollable')
    const content = viewport.get('.node-explorer__content')
    viewport.element.scrollTop =
      parseInt(content.element.style.height) - 7 * 24 - 8
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper).at(-1)).toBe(last)
    expect(reads).toBeLessThan(50)
    await wrapper.get(`[data-node-path="${last}"]`).trigger('click')
    expect(wrapper.emitted('node-selected').at(-1)[0].path).toBe(last)

    await wrapper.setProps({ revealNode: { type: 'data', path: last } })
    await settle()
    expect(scrolledPath()).toBe(last)
  })

  test('reaches and selects a match after a tree taller than the browser limit', async () => {
    let orders = { name: 'Buyer' }
    for (let i = 0; i < 10; i++) {
      orders = {
        name: 'Orders',
        type: 'array',
        node_type: 'object',
        nodes: [orders],
      }
    }
    const wrapper = await mountExplorer({
      nodesHierarchy: [
        {
          name: 'Data',
          type: 'data',
          nodes: [
            {
              name: 'Sources',
              nodes: [orders, { name: 'Buyer last', identifier: 'last' }],
            },
          ],
        },
      ],
    })
    vi.useFakeTimers()
    await search(wrapper, 'Buyer')
    const viewport = wrapper.get('.node-explorer-tab__scrollable')
    const height = parseInt(
      viewport.get('.node-explorer__content').element.style.height
    )
    expect(height).toBeLessThan(16_000_000)
    Object.defineProperty(viewport.element, 'clientHeight', { value: 360 })
    viewport.element.scrollTop = height - 360
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper).at(-1)).toBe('Sources.last')
    await wrapper.get('[data-node-path="Sources.last"]').trigger('click')
    expect(wrapper.emitted('node-selected').at(-1)[0].path).toBe('Sources.last')
    viewport.element.scrollTop = 0
    await viewport.trigger('scroll')
    expect(visiblePaths(wrapper)[0]).toBe('Sources')
  })

  test('matches field names in order after 300 ms, ignoring sample values and identifiers', async () => {
    const getValue = vi.fn(() => 'Alice')
    const wrapper = await mountExplorer({
      nodesHierarchy: [
        {
          name: 'Data',
          type: 'data',
          getValue,
          nodes: [
            {
              name: 'Form',
              nodes: [
                { name: 'Name', identifier: 'field_5' },
                { name: 'Last name', identifier: 'field_2' },
                { name: 'Name', identifier: 'field_1' },
                { name: 'Address', identifier: 'field_6' },
              ],
            },
          ],
        },
      ],
    })
    vi.useFakeTimers()
    getValue.mockClear()

    await wrapper.get('.select__search-input').setValue('  NaME ')
    await vi.advanceTimersByTimeAsync(299)
    expect(visiblePaths(wrapper)).toContain('Form.field_6')
    await vi.advanceTimersByTimeAsync(1)
    expect(visiblePaths(wrapper)).toEqual([
      'Form',
      'Form.field_5',
      'Form.field_2',
      'Form.field_1',
    ])

    await search(wrapper, 'last name')
    expect(visiblePaths(wrapper)).toEqual(['Form', 'Form.field_2'])
    await search(wrapper, 'Alice')
    expect(visiblePaths(wrapper)).toEqual([])
    await search(wrapper, 'field_2')
    expect(visiblePaths(wrapper)).toEqual([])
    expect(getValue).not.toHaveBeenCalled()
  })

  test('allows expanding branches after clearing a search with whitespace', async () => {
    const wrapper = await mountExplorer()
    vi.useFakeTimers()

    await search(wrapper, 'Name')
    await search(wrapper, '   ')
    expect(visiblePaths(wrapper)).toEqual([
      'data_source',
      'data_source.projects',
    ])

    await wrapper
      .get('[data-node-path="data_source.projects"]')
      .trigger('click')
    expect(visiblePaths(wrapper)).toContain('data_source.projects.field_1')
  })

  test('matches an array or its fields across all indexes without leaking previous matches', async () => {
    const wrapper = await mountExplorer({
      nodesHierarchy: [
        {
          name: 'Data',
          type: 'data',
          nodes: [
            {
              name: 'Sources',
              nodes: [
                {
                  name: 'Orders',
                  identifier: '5',
                  type: 'array',
                  node_type: 'object',
                  nodes: [
                    { name: 'Buyer name', identifier: '1' },
                    { name: 'Buyer email', identifier: '2' },
                  ],
                },
              ],
            },
          ],
        },
      ],
    })
    vi.useFakeTimers()

    await search(wrapper, 'buyer')
    expect(visiblePaths(wrapper)).toEqual([
      'Sources',
      'Sources.5',
      'Sources.5.*',
      'Sources.5.*.1',
      'Sources.5.*.2',
      'Sources.5.0',
      'Sources.5.0.1',
      'Sources.5.0.2',
      'Sources.5.1',
      'Sources.5.1.1',
      'Sources.5.1.2',
      'Sources.5.2',
      'Sources.5.2.1',
      'Sources.5.2.2',
    ])
    await search(wrapper, 'email')
    expect(visiblePaths(wrapper)).toContain('Sources.5.0.2')
    expect(visiblePaths(wrapper)).not.toContain('Sources.5.0.1')
    await search(wrapper, 'orders')
    expect(visiblePaths(wrapper)).toEqual([
      'Sources',
      'Sources.5',
      'Sources.5.*',
      'Sources.5.0',
      'Sources.5.1',
      'Sources.5.2',
    ])
    await search(wrapper, 'absent')
    expect(visiblePaths(wrapper)).toEqual([])
  })

  test('cancels a pending search when switching tabs or resetting results', async () => {
    const wrapper = await mountExplorer()
    vi.useFakeTimers()
    const tabs = wrapper.findAll('.tabs__item')

    await wrapper.get('.select__search-input').setValue('Name')
    await tabs[1].trigger('click')
    await vi.advanceTimersByTimeAsync(300)
    expect(visiblePaths(wrapper)).toEqual(['Text', 'Text.concat', 'Text.upper'])
    await search(wrapper, 'CON')
    expect(visiblePaths(wrapper)).toEqual(['Text', 'Text.concat'])

    await tabs[2].trigger('click')
    await search(wrapper, 'less')
    expect(visiblePaths(wrapper)).toEqual([
      'Comparison',
      'Comparison.less_than',
    ])
    await search(wrapper, 'absent')
    expect(wrapper.text()).toContain('nodeExplorer.noResults')
    await wrapper.get('.select__search-input').setValue('pending')
    await wrapper.get('.node-explorer__content--empty a').trigger('click')
    await vi.advanceTimersByTimeAsync(300)
    expect(visiblePaths(wrapper)).toEqual([
      'Comparison',
      'Comparison.less_than',
    ])
  })

  test.each(['simple', 'advanced'])(
    'selects a field across all rows with the value picker in %s mode',
    async (mode) => {
      const wrapper = await mountExplorer({
        mode,
        allowNodeSelection: 'value',
        nodesHierarchy: [
          {
            name: 'Data',
            type: 'data',
            nodes: [
              {
                name: 'Data records',
                identifier: 'table',
                type: 'object',
                nodes: [
                  {
                    name: 'Orders',
                    identifier: '5',
                    type: 'array',
                    node_type: 'object',
                    nodes: [
                      {
                        name: 'Country',
                        identifier: 'field_10',
                        type: 'string',
                      },
                    ],
                  },
                ],
              },
            ],
          },
        ],
      })
      await wrapper.get('[data-node-path="table.5"]').trigger('click')
      await wrapper.get('[data-node-path="table.5.*"]').trigger('click')
      const row = wrapper.get('[data-node-path="table.5.*.field_10"]')
      const select = row.get('.data-explorer-node__select-node')
      expect(select.text()).toBe('dataExplorerNode.selectNode')
      expect(
        wrapper
          .get('[data-node-path="table.5"]')
          .find('.data-explorer-node__select-node')
          .exists()
      ).toBe(false)
      await select.trigger('click')
      expect(wrapper.emitted('node-selected').at(-1)).toEqual([
        expect.objectContaining({ path: 'table.5.*.field_10' }),
      ])
      await wrapper.setProps({ allowNodeSelection: 'none' })
      expect(row.find('.data-explorer-node__select-node').exists()).toBe(false)
    }
  )

  test('opens the functions tab and scrolls to a revealed function', async () => {
    const wrapper = await mountExplorer()
    expect(activeTabTitle(wrapper)).toBe('Data')

    await wrapper.setProps({ revealNode: { type: 'function', name: 'upper' } })
    await settle()

    expect(activeTabTitle(wrapper)).toBe('Functions')
    expect(scrolledPath()).toBe('Text.upper')
    expect(
      wrapper
        .find('[data-node-path="Text.upper"]')
        .classes('node-explorer-content__content--revealed')
    ).toBe(true)
  })

  test('opens the operators tab and scrolls to a revealed operator', async () => {
    const wrapper = await mountExplorer()

    await wrapper.setProps({ revealNode: { type: 'operator', name: '<' } })
    await settle()

    expect(activeTabTitle(wrapper)).toBe('Operators')
    expect(scrolledPath()).toBe('Comparison.less_than')
  })

  test('reveals a node passed when the explorer mounts', async () => {
    const wrapper = await mountExplorer({
      revealNode: { type: 'operator', name: '<' },
    })

    expect(activeTabTitle(wrapper)).toBe('Operators')
    expect(scrolledPath()).toBe('Comparison.less_than')
  })

  test('opens the data tab and expands the parents of a revealed data node', async () => {
    const wrapper = await mountExplorer({
      revealNode: { type: 'function', name: 'concat' },
    })
    expect(activeTabTitle(wrapper)).toBe('Functions')

    await wrapper.setProps({
      revealNode: { type: 'data', path: 'data_source.projects.field_1' },
    })
    await settle()

    expect(activeTabTitle(wrapper)).toBe('Data')
    expect(scrolledPath()).toBe('data_source.projects.field_1')
  })

  test('clears the search without unselecting the revealed data node', async () => {
    const wrapper = await mountExplorer({
      revealNode: { type: 'function', name: 'concat' },
    })
    vi.useFakeTimers()
    await wrapper.get('.select__search-input').setValue('upp')
    const unselectedCount = wrapper.emitted('node-unselected').length

    await wrapper.setProps({
      revealNode: { type: 'data', path: 'data_source.projects.field_1' },
    })
    await settle()

    await vi.advanceTimersByTimeAsync(300)
    expect(wrapper.get('.select__search-input').element.value).toBe('')
    expect(visiblePaths(wrapper)).toContain('data_source.projects.field_1')
    expect(wrapper.emitted('node-unselected')).toHaveLength(unselectedCount)
  })

  test('ignores a node the explorer does not have', async () => {
    const wrapper = await mountExplorer()

    await wrapper.setProps({ revealNode: { type: 'function', name: 'nope' } })
    await settle()

    expect(activeTabTitle(wrapper)).toBe('Data')
    expect(scrollIntoView).not.toHaveBeenCalled()
  })

  test('only reveals data nodes in simple mode', async () => {
    const wrapper = await mountExplorer({ mode: 'simple' })

    await wrapper.setProps({ revealNode: { type: 'function', name: 'upper' } })
    await settle()

    expect(scrollIntoView).not.toHaveBeenCalled()

    await wrapper.setProps({
      revealNode: { type: 'data', path: 'data_source.projects' },
    })
    await settle()

    expect(scrolledPath()).toBe('data_source.projects')
  })
})
