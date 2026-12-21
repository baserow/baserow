import { vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import ApplicationBuilderFormulaInput from '@baserow/modules/builder/components/ApplicationBuilderFormulaInput.vue'

describe('ApplicationBuilderFormulaInput sources', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.useRealTimers()
    await testApp.afterEach()
  })

  const row = (path) => testApp.body.get(`[data-node-path="${path}"]`)
  const preview = (path) => row(path).find('.node-explorer-content__value')

  const mountSourceEditor = async ({
    shared = false,
    formula = '',
    showDataSourceOrder = null,
  } = {}) => {
    const source = (id, name) => ({
      id,
      name,
      type: 'local_baserow_get_row',
      schema: {
        type: 'object',
        properties: { field_1: { type: 'string', title: 'Amount' } },
      },
    })
    const page = reactive({
      id: 1,
      _: {},
      dataSources: [
        source(8, 'Customers'),
        source(9, 'Order lines'),
        source(10, 'Invoices'),
      ],
      contents: { 8: { Amount: 0 } },
    })
    const sharedPage = reactive({
      id: 2,
      shared: true,
      _: {},
      dataSources: [source(11, 'Settings')],
      contents: {},
    })
    const builder = {
      pages: [
        page,
        sharedPage,
        { id: 3, dataSources: [source(12, 'Other page')] },
      ],
    }
    const owner = shared ? sharedPage : page
    const dataSource = shared ? sharedPage.dataSources[0] : page.dataSources[1]
    const wrapper = await testApp.mount(ApplicationBuilderFormulaInput, {
      props: {
        value: { formula, mode: 'simple', format: 'markdown' },
        allowedFormats: ['plain', 'markdown'],
        dataProvidersAllowed: ['data_source'],
      },
      global: {
        stubs: { Teleport: false },
        provide: {
          applicationContext: { builder, page: owner, dataSource },
          currentPage: page,
          elementPage: owner,
          showDataSourceOrder,
        },
      },
    })
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    return { wrapper, page }
  }

  const locked = '.node-explorer-content--restricted'
  const restriction = '.node-explorer-content__restriction'
  const names = () =>
    testApp.body
      .findAll('.node-explorer-content__name')
      .map((node) => node.text())

  test('keeps locked sources under Data records without inserting or expanding them', async () => {
    const { wrapper } = await mountSourceEditor()
    const body = testApp.body
    expect(names()).toEqual([
      'dataProviderType.dataSource',
      'Settings',
      'Customers',
      'Order lines',
      'Invoices',
    ])
    const rows = body.findAll(locked)
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('dataRestrictions.sourceSelfTag')
    expect(rows[1].text()).toContain('dataRestrictions.sourceOrderTag')
    for (const item of rows) {
      expect(item.get('.iconoir-lock').exists()).toBe(true)
      expect(item.get(restriction).attributes('aria-disabled')).toBe('true')
      expect(item.find('[data-node-path]').exists()).toBe(false)
      expect(item.find('.node-explorer-content__value').exists()).toBe(false)
      await item.get(restriction).trigger('click')
    }
    expect(wrapper.emitted('input')).toBeUndefined()
    expect(names()).not.toContain('Amount')
    await row('data_source.8').trigger('click')
    expect(preview('data_source.8.field_1').text()).toBe('0')
    expect(body.text()).toContain(
      'formulaInputExplorerContext.useAdvancedInput'
    )
  })

  test.each([false, true])(
    'searches locked and usable names in the same group (shared owner: %s)',
    async (shared) => {
      const { wrapper, page } = await mountSourceEditor({ shared })
      const body = testApp.body
      const input = body.get('.select__search-input')
      vi.useFakeTimers()
      const search = async (term) => {
        await input.setValue(term)
        await vi.advanceTimersByTimeAsync(300)
      }
      const matches = () => body.find(locked)
      await search('  INV ')
      expect(names()).toEqual(['dataProviderType.dataSource', 'Invoices'])
      expect(matches().text()).toContain('Invoices')
      expect(matches().get(restriction).attributes('aria-label')).toContain(
        shared
          ? 'dataRestrictions.sourceShared'
          : 'dataRestrictions.sourceOrder'
      )
      expect(body.text()).not.toContain(
        'formulaInputExplorerContext.useAdvancedInput'
      )
      expect(body.get('.formula-input-explorer-context__format').exists()).toBe(
        true
      )
      expect(matches().find('button').exists()).toBe(false)
      await matches().get(restriction).trigger('click')
      expect(wrapper.emitted('input')).toBeUndefined()
      await search('Amount')
      expect(matches().exists()).toBe(false)
      if (shared) {
        expect(body.text()).toContain('nodeExplorer.noResults')
        await body
          .get('.node-explorer__content--empty .button')
          .trigger('click')
        expect(input.element.value).toBe('')
        expect(body.findAll(locked)).toHaveLength(4)
      } else {
        expect(row('data_source.8.field_1').text()).toContain('Amount')
        page.dataSources[0].name = 'Invoice customers'
        await search('inv')
        expect(names()).toEqual([
          'dataProviderType.dataSource',
          'Invoice customers',
          'Invoices',
        ])
        expect(row('data_source.8').text()).toContain('Invoice customers')
        expect(matches().text()).toContain('Invoices')
      }
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test('windows thousands of locked sources including search results', async () => {
    const { wrapper, page } = await mountSourceEditor()
    page.dataSources.push(
      ...Array.from({ length: 1999 }, (_, i) => ({
        id: 100 + i,
        name: `Invoice ${i + 1}`,
      }))
    )
    await nextTick()
    const body = testApp.body
    const viewport = body.get('.node-explorer-tab__scrollable')
    const scrollToEnd = async () => {
      const tree = body.get('.node-explorer__content--windowed')
      expect(body.findAll(locked).length).toBeLessThan(80)
      expect(names()).toContain('Invoices')
      expect(names()).not.toContain('Invoice 1999')
      viewport.element.scrollTop = parseInt(tree.element.style.height) - 240
      await viewport.trigger('scroll')
      expect(names()).toContain('Invoice 1999')
      expect(names()).not.toContain('Invoices')
      expect(body.findAll(locked).length).toBeLessThan(80)
    }
    await scrollToEnd()
    const input = body.get('.select__search-input')
    vi.useFakeTimers()
    await input.setValue('inv')
    await vi.advanceTimersByTimeAsync(300)
    await scrollToEnd()
    await input.setValue('invoice 1999')
    await vi.advanceTimersByTimeAsync(300)
    expect(viewport.element.scrollTop).toBe(0)
    expect(names()).toEqual(['dataProviderType.dataSource', 'Invoice 1999'])
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('restores a saved path warning after a rejected non-adjacent move', async () => {
    const { wrapper, page } = await mountSourceEditor({
      formula: "get('data_source.10.field_1')",
    })
    const body = testApp.body
    page.dataSources.splice(2, 0, { id: 13, name: 'Quotes' })
    testApp.mock.onPatch('builder/data-source/10/move/').replyOnce(400)
    const move = testApp.store.dispatch('dataSource/move', {
      page,
      dataSourceId: 10,
      beforeDataSourceId: 9,
    })
    await nextTick()
    expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
    await expect(move).rejects.toThrow()
    await nextTick()
    expect(page.dataSources.map(({ id }) => id)).toEqual([8, 9, 13, 10])
    expect(wrapper.get('.get-formula-component').classes()).toContain(
      'get-formula-component--error'
    )
    expect(body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.sourceOrder'
    )
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('opens the order list for a later source without inserting it', async () => {
    const showDataSourceOrder = vi.fn()
    const { wrapper } = await mountSourceEditor({ showDataSourceOrder })
    const body = testApp.body
    const input = body.get('.select__search-input')
    vi.useFakeTimers()
    expect(body.get(locked + ' button').text()).toBe(
      'dataRestrictions.reorderSources'
    )
    await input.setValue('Order lines')
    await vi.advanceTimersByTimeAsync(300)
    expect(body.get(locked).find('button').exists()).toBe(false)

    await input.setValue('inv')
    await vi.advanceTimersByTimeAsync(300)
    const link = body.get(locked + ' button')
    expect(link.text()).toBe('dataRestrictions.reorderSources')
    expect(showDataSourceOrder).not.toHaveBeenCalled()
    await link.trigger('click')
    await vi.advanceTimersByTimeAsync(10)
    expect(showDataSourceOrder).toHaveBeenCalledWith(10)
    expect(wrapper.emitted('input')).toBeUndefined()
    expect(body.find('.node-explorer').exists()).toBe(false)
  })

  test('keeps focus in the teleported explorer and handles Escape before a parent modal', async () => {
    const { wrapper } = await mountSourceEditor()
    const body = testApp.body
    const editor = wrapper.get('.ProseMirror')
    editor.element.focus()
    const search = body.get('.select__search-input')
    search.element.focus()
    await nextTick()
    expect(document.activeElement).toBe(search.element)
    const tag = body.get(restriction)
    tag.element.focus()
    expect(body.get('.tooltip__content').text()).toBe(
      'dataRestrictions.sourceSelf'
    )
    const escape = async (target) => {
      await target.trigger('keydown', { key: 'Escape' })
      await target.trigger('keyup', { key: 'Escape' })
      await nextTick()
    }
    const modal = vi.fn()
    window.addEventListener('keyup', modal)
    try {
      await escape(tag)
      expect(body.find('.formula-input-explorer-context').exists()).toBe(false)
      expect(modal).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('keyup', modal)
    }
  })

  test('diagnoses a saved source path and clears the error after a move without saving', async () => {
    const { wrapper, page } = await mountSourceEditor({
      formula: "get('data_source.10.field_1')",
    })
    const body = testApp.body
    const chip = () => wrapper.get('.get-formula-component')
    expect(body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.sourceOrder'
    )
    expect(chip().text()).toContain('Invoices')
    page.dataSources[2].name = 'Renamed'
    await nextTick()
    expect(chip().text()).toContain('Renamed')
    await testApp.store.dispatch('dataSource/forceMove', {
      page,
      dataSourceId: 10,
      beforeDataSourceId: 9,
    })
    await nextTick()
    expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
    expect(chip().classes()).not.toContain('get-formula-component--error')
    expect(row('data_source.10').text()).toContain('Renamed')
    expect(body.findAll(locked)).toHaveLength(1)
    expect(body.get(locked).text()).toContain('Order lines')
    page.dataSources.splice(1, 1)
    await nextTick()
    expect(chip().classes()).toContain('get-formula-component--error')
    expect(chip().text()).toContain('data_source_10')
    expect(wrapper.emitted('input')).toBeUndefined()
  })
})
