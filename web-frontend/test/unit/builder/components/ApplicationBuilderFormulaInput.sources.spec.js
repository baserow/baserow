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
          serviceFilterForm: {},
          showDataSourceOrder,
        },
      },
    })
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    return { wrapper, page }
  }

  test('explains unavailable sources separately and restores the expanded tree', async () => {
    const { wrapper } = await mountSourceEditor()
    const body = testApp.body
    await row('data_source.8').trigger('click')
    expect(preview('data_source.8.field_1').text()).toBe('0')
    expect(body.get('.node-explorer__restrictions').text()).toContain(
      'nodeExplorer.unavailableCount - 2'
    )
    const viewport = body.get('.node-explorer-tab__scrollable').element
    viewport.scrollTop = 42
    const why = body.get('.node-explorer__restrictions button')
    await why.trigger('click')
    const panel = body.get('.node-explorer-restrictions')
    expect(panel.text()).toContain('dataRestrictions.sourceFilter')
    expect(panel.text()).toContain('Order lines')
    expect(panel.text()).not.toContain('Invoices')
    const groups = panel.findAll('[aria-expanded]')
    expect(groups.map((group) => group.attributes('aria-expanded'))).toEqual([
      'true',
      'false',
    ])
    await groups[1].trigger('click')
    expect(panel.text()).toContain('Invoices')
    const tags = panel.findAll('[tabindex="0"]')
    expect(tags.map((tag) => tag.attributes('aria-label'))).toEqual([
      'dataRestrictions.sourceSelf',
      'dataRestrictions.sourceOrder',
    ])
    await panel.get('.node-explorer-restrictions__item').trigger('click')
    expect(wrapper.emitted('input')).toBeUndefined()
    expect(body.text()).not.toContain(
      'formulaInputExplorerContext.useAdvancedInput'
    )
    expect(body.get('.formula-input-explorer-context__format').exists()).toBe(
      true
    )
    await panel.get('.node-explorer-restrictions__back').trigger('click')
    await nextTick()
    expect(document.activeElement).toBe(
      body.get('.node-explorer__restrictions button').element
    )
    expect(body.get('.node-explorer-tab__scrollable').element.scrollTop).toBe(
      42
    )
    expect(preview('data_source.8.field_1').text()).toBe('0')
    expect(body.text()).toContain(
      'formulaInputExplorerContext.useAdvancedInput'
    )
  })

  test.each([false, true])(
    'searches only source names and separates locked matches (shared owner: %s)',
    async (shared) => {
      const { wrapper, page } = await mountSourceEditor({ shared })
      const body = testApp.body
      const input = body.get('.select__search-input')
      vi.useFakeTimers()
      const search = async (term) => {
        await input.setValue(term)
        await vi.advanceTimersByTimeAsync(300)
      }
      const matches = () => body.find('.node-explorer-tab__unavailable')
      await search('  INV ')
      expect(body.text()).toContain('nodeExplorer.noUsableResults')
      expect(matches().text()).toContain('Invoices')
      expect(matches().text()).toContain('dataProviderType.dataSource')
      expect(matches().text()).toContain(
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
      await matches().get('li').trigger('click')
      expect(wrapper.emitted('input')).toBeUndefined()
      await search('Amount')
      expect(matches().exists()).toBe(false)
      if (shared) {
        expect(body.text()).toContain('nodeExplorer.noResults')
        await body
          .get('.node-explorer__content--empty .button')
          .trigger('click')
        expect(input.element.value).toBe('')
        expect(body.get('.node-explorer__restrictions').text()).toContain(
          'nodeExplorer.unavailableCount - 4'
        )
      } else {
        expect(row('data_source.8.field_1').text()).toContain('Amount')
        page.dataSources[0].name = 'Invoice customers'
        await search('inv')
        expect(body.text()).not.toContain('nodeExplorer.noUsableResults')
        expect(row('data_source.8').text()).toContain('Invoice customers')
        expect(matches().text()).toContain('Invoices')
      }
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test('bounds long groups and searches, keeping the next page in focus', async () => {
    const { wrapper, page } = await mountSourceEditor()
    page.dataSources.push(
      ...Array.from({ length: 1999 }, (_, i) => ({
        id: 100 + i,
        name: `Invoice ${i + 1}`,
      }))
    )
    await nextTick()
    const body = testApp.body
    const lastPage = async (container) => {
      const items = () => container.findAll('li')
      expect(items()).toHaveLength(40)
      expect(items()[0].text()).toContain('Invoices')
      await container.get('.paginator__content-input').setValue('50')
      await nextTick()
      expect(items()).toHaveLength(40)
      expect(items().at(-1).text()).toContain('Invoice 1999')
      expect(document.activeElement).toBe(items()[0].element)
    }

    expect(body.get('.node-explorer__restrictions').text()).toContain(
      'nodeExplorer.unavailableCount - 2001'
    )
    await body.get('.node-explorer__restrictions button').trigger('click')
    const panel = body.get('.node-explorer-restrictions')
    const groups = panel.findAll('[aria-expanded]')
    expect(groups[1].text()).toContain('(2000)')
    await groups[0].trigger('click')
    await groups[1].trigger('click')
    await lastPage(panel)
    await panel.get('.node-explorer-restrictions__back').trigger('click')

    const input = body.get('.select__search-input')
    vi.useFakeTimers()
    await input.setValue('inv')
    await vi.advanceTimersByTimeAsync(300)
    await lastPage(body.get('.node-explorer-tab__unavailable'))
    await input.setValue('invoice 1')
    await vi.advanceTimersByTimeAsync(300)
    expect(body.get('.paginator__content-input').element.value).toBe('1')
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
    await input.setValue('Order lines')
    await vi.advanceTimersByTimeAsync(300)
    expect(
      body.get('.node-explorer-tab__unavailable').find('button').exists()
    ).toBe(false)

    await input.setValue('inv')
    await vi.advanceTimersByTimeAsync(300)
    const link = body.get('.node-explorer-tab__unavailable button')
    expect(link.text()).toBe('dataRestrictions.reorderSources')
    expect(showDataSourceOrder).not.toHaveBeenCalled()
    await link.trigger('click')
    await vi.advanceTimersByTimeAsync(10)
    expect(showDataSourceOrder).toHaveBeenCalledWith(10)
    expect(wrapper.emitted('input')).toBeUndefined()
    expect(body.find('.node-explorer').exists()).toBe(false)
  })

  test.each(['pointer', 'keyboard'])(
    'Back keeps the explorer open when activated by %s',
    async (activation) => {
      await mountSourceEditor()
      const body = testApp.body
      const why = body.get('.node-explorer__restrictions button')
      await why.trigger('mousedown')
      await why.trigger('mouseup')
      await why.trigger('click')
      const back = body.get('.node-explorer-restrictions__back')

      // Browsers can flush Vue's update between the button and body listeners.
      // Synthetic events run both synchronously, so reproduce the unmount here.
      back.element.addEventListener(
        'click',
        (event) => {
          // happy-dom recomputes the path from the live DOM on every call.
          // Keep the original dispatch path as browsers do.
          const path = event.composedPath()
          event.composedPath = () => path
          back.element.remove()
        },
        { once: true }
      )
      if (activation === 'pointer') {
        await back.trigger('mousedown')
        await back.trigger('mouseup')
      }
      await back.trigger('click', { detail: activation === 'pointer' ? 1 : 0 })
      await nextTick()
      expect(document.activeElement).toBe(why.element)

      // A keyboard click has no mousedown to replace Back's detached target.
      await why.trigger('keydown', { key: 'Enter' })
      await why.trigger('click', { detail: 0 })
      await why.trigger('keyup', { key: 'Enter' })
      expect(body.find('.node-explorer-restrictions').exists()).toBe(true)

      await body.trigger('mousedown')
      await body.trigger('mouseup')
      await body.trigger('click')
      expect(body.find('.formula-input-explorer-context').exists()).toBe(false)
    }
  )

  test('keeps focus in the teleported explorer and handles Escape before a parent modal', async () => {
    const { wrapper } = await mountSourceEditor()
    const body = testApp.body
    const editor = wrapper.get('.ProseMirror')
    editor.element.focus()
    const search = body.get('.select__search-input')
    search.element.focus()
    await nextTick()
    expect(document.activeElement).toBe(search.element)
    const why = body.get('.node-explorer__restrictions button')
    await why.trigger('click')
    const tag = body.get('.node-explorer-restrictions__tag')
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
      expect(body.find('.node-explorer-restrictions').exists()).toBe(false)
      expect(document.activeElement).toBe(why.element)
      await escape(why)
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
    expect(body.get('.node-explorer__restrictions').text()).toContain(
      'nodeExplorer.unavailableCount - 1'
    )
    page.dataSources.splice(1, 1)
    await nextTick()
    expect(chip().classes()).toContain('get-formula-component--error')
    expect(chip().text()).toContain('data_source_10')
    expect(wrapper.emitted('input')).toBeUndefined()
  })
})
