import { nextTick } from 'vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import FormulaInputExplorerContext from '@baserow/modules/core/components/formula/FormulaInputExplorerContext.vue'

describe('FormulaInputExplorerContext', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const formatOptions = [
    { value: 'plain', name: 'Plain text' },
    { value: 'markdown', name: 'Markdown' },
  ]

  async function mountContext(props = {}, stubs = {}) {
    const wrapper = await testApp.mount(FormulaInputExplorerContext, {
      props: { enabledModes: ['simple'], mode: 'simple', ...props },
      global: { stubs },
    })
    // The context only renders its content once it has been opened.
    wrapper.vm.getRootContext().forceRender()
    await nextTick()
    return wrapper
  }

  const footer = (wrapper) =>
    wrapper.find('.formula-input-explorer-context__footer')

  const segments = (wrapper) =>
    wrapper.findAll(
      '.formula-input-explorer-context__format .segment-control__button'
    )

  it('renders no footer without the mode toggle nor a format to pick', async () => {
    const wrapper = await mountContext()

    expect(footer(wrapper).exists()).toBe(false)
  })

  it('explains when simple mode has no data and keeps expert mode available', async () => {
    const wrapper = await mountContext(
      {
        enabledModes: ['simple', 'advanced'],
        nodesHierarchy: [{ name: 'Functions', type: 'function', nodes: [] }],
      },
      { Teleport: false }
    )
    expect(testApp.body.get('[role="status"]').text()).toBe(
      'nodeExplorer.noDataAvailable'
    )
    expect(footer(testApp.body).text()).toContain(
      'formulaInputExplorerContext.useAdvancedInput'
    )
    await wrapper.setProps({ loading: true })
    expect(testApp.body.find('[role="status"]').exists()).toBe(false)
    await wrapper.setProps({ loading: false, mode: 'advanced' })
    expect(testApp.body.find('[role="status"]').exists()).toBe(false)
  })

  describe('mode toggle', () => {
    it('offers the mode toggle when both modes are enabled', async () => {
      const wrapper = await mountContext({
        mode: 'advanced',
        enabledModes: ['simple', 'advanced'],
      })

      expect(footer(wrapper).exists()).toBe(true)
      expect(footer(wrapper).text()).toContain(
        'formulaInputExplorerContext.useSimpleInput'
      )
    })

    it.each([
      ['simple', 'advanced'],
      ['advanced', 'simple'],
    ])(
      'keeps the %s mode switch available during searches without restrictions',
      async (mode, nextMode) => {
        const wrapper = await mountContext(
          {
            mode,
            enabledModes: ['simple', 'advanced'],
            nodesHierarchy: [
              {
                name: 'Data',
                type: 'data',
                nodes: [{ name: 'Previous node' }],
              },
            ],
          },
          { Teleport: false }
        )
        await testApp.body.get('.select__search-input').setValue('previous')
        await nextTick()
        await footer(testApp.body).get('.button-text').trigger('click')
        expect(wrapper.emitted('mode-changed')).toEqual([[nextMode]])
      }
    )

    it('switches to the other mode', async () => {
      const wrapper = await mountContext({
        mode: 'advanced',
        enabledModes: ['simple', 'advanced'],
      })

      await footer(wrapper).find('.button-text').trigger('click')

      expect(wrapper.emitted('mode-changed')).toEqual([['simple']])
    })

    it.each([['advanced'], ['simple']])(
      'has nothing to switch to when only %s is enabled',
      async (mode) => {
        const wrapper = await mountContext({ mode, enabledModes: [mode] })

        expect(footer(wrapper).exists()).toBe(false)
      }
    )
  })

  describe('format picker', () => {
    it('renders the format picker on its own', async () => {
      const wrapper = await mountContext({ formatOptions })

      const picker = wrapper.find('.formula-input-explorer-context__format')
      expect(picker.attributes('aria-label')).toBe(
        'formulaInputExplorerContext.formatLabel'
      )
      expect(segments(wrapper).map((segment) => segment.text())).toEqual([
        'Plain text',
        'Markdown',
      ])
      expect(wrapper.text()).not.toContain(
        'formulaInputExplorerContext.useAdvancedInput'
      )
    })

    it('renders no format picker with a single format', async () => {
      const wrapper = await mountContext({
        enabledModes: ['simple', 'advanced'],
        formatOptions: [formatOptions[0]],
      })

      expect(footer(wrapper).exists()).toBe(true)
      expect(
        wrapper.find('.formula-input-explorer-context__format').exists()
      ).toBe(false)
    })

    it('marks the current format as active', async () => {
      const wrapper = await mountContext({ formatOptions, format: 'markdown' })

      expect(
        wrapper
          .find(
            '.formula-input-explorer-context__format .segment-control__button--active'
          )
          .text()
      ).toBe('Markdown')
    })

    it('falls back to the first format when the current one is unknown', async () => {
      const wrapper = await mountContext({ formatOptions, format: 'html' })

      expect(
        wrapper
          .find(
            '.formula-input-explorer-context__format .segment-control__button--active'
          )
          .text()
      ).toBe('Plain text')
    })

    it('emits the picked format', async () => {
      const wrapper = await mountContext({ formatOptions })

      await segments(wrapper).at(1).trigger('click')

      expect(wrapper.emitted('format-changed')).toEqual([['markdown']])
    })

    it('emits nothing when the active format is picked again', async () => {
      const wrapper = await mountContext({ formatOptions, format: 'markdown' })

      await segments(wrapper).at(1).trigger('click')

      expect(wrapper.emitted('format-changed')).toBeUndefined()
    })
  })
})
