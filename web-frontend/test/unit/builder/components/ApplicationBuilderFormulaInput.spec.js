import { vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'
import ApplicationBuilderFormulaInput from '@baserow/modules/builder/components/ApplicationBuilderFormulaInput.vue'
import FormulaInputField from '@baserow/modules/core/components/formula/FormulaInputField.vue'

describe('ApplicationBuilderFormulaInput', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    vi.useRealTimers()
    await testApp.afterEach()
  })

  const mountInput = (value, attrs = {}) => {
    const page = { id: 1, elements: [], dataSources: [], _: {} }
    const builder = { id: 1, pages: [page] }
    return testApp.mount(ApplicationBuilderFormulaInput, {
      props: { value },
      attrs,
      global: {
        provide: {
          applicationContext: { builder, page, mode: 'editing' },
          elementPage: page,
        },
      },
    })
  }

  const formulaInput = (wrapper) => wrapper.findComponent(FormulaInputField)

  const mountExplorer = (context, dataProvidersAllowed, formula = '') =>
    testApp.mount(ApplicationBuilderFormulaInput, {
      props: { value: { formula, mode: 'simple' }, dataProvidersAllowed },
      global: {
        stubs: { Teleport: false },
        provide: { applicationContext: context, elementPage: context.page },
      },
    })

  const row = (path) => testApp.body.get(`[data-node-path="${path}"]`)
  const preview = (path) => row(path).find('.node-explorer-content__value')

  const mountCustomers = async (result) => {
    const source = {
      id: 8,
      name: 'Customers',
      type: 'local_baserow_list_rows',
      schema: {
        type: 'array',
        items: {
          type: 'object',
          properties: { field_1: { type: 'string', title: 'Name' } },
        },
      },
    }
    const page = reactive({
      id: 1,
      _: {},
      dataSources: [source],
      contents: { 8: result },
    })
    const builder = { pages: [page, { id: 2, shared: true }] }
    const wrapper = await mountExplorer({ builder, page }, ['data_source'])
    return { wrapper, page }
  }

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

  const element = (id, type, name, namespace = []) => ({
    id,
    type,
    label: name && { formula: `'${name}'` },
    _: { elementNamespacePath: namespace },
  })

  const editorPage = (id, elements, options = {}) => {
    for (const item of elements) item.page_id = id
    return reactive({
      id,
      _: {},
      orderedElements: elements,
      elementMap: Object.fromEntries(elements.map((item) => [item.id, item])),
      dataSources: [],
      formData: {},
      ...options,
    })
  }

  async function openEditor({
    page,
    currentPage = page,
    editingDataSourceName,
    context,
    providers,
    formula = '',
  }) {
    const builder = {
      pages: [
        ...new Set([page, currentPage]),
        ...(!page.shared ? [editorPage(98, [], { shared: true })] : []),
        editorPage(99, [element(99, 'input_text', 'Other page')]),
      ],
    }
    const wrapper = await testApp.mount(ApplicationBuilderFormulaInput, {
      props: {
        value: { formula, mode: 'simple' },
        dataProvidersAllowed: providers,
      },
      global: {
        stubs: { Teleport: false },
        provide: {
          applicationContext: { builder, page, ...context },
          currentPage,
          editingDataSourceName,
          elementPage: page,
        },
      },
    })
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    return wrapper
  }

  async function seeWhy(count) {
    const body = testApp.body
    const footer = body.get('.node-explorer__restrictions')
    expect(footer.text()).toContain(`nodeExplorer.unavailableCount - ${count}`)
    await footer.get('button').trigger('click')
    const panel = body.get('.node-explorer-restrictions')
    for (const toggle of panel.findAll('[aria-expanded="false"]')) {
      await toggle.trigger('click')
    }
    return panel
  }

  test.each([undefined, { id: 8, name: 'Orders' }])(
    'keeps the page of a source modal that inherits a shared element (%s)',
    async (dataSource) => {
      const page = editorPage(1, [], {
        query_params: [{ type: 'text', name: 'city' }],
        parameters: { city: 'Paris' },
      })
      const shared = editorPage(2, [element(3, 'button')], { shared: true })
      await openEditor({
        page,
        editingDataSourceName: 'Orders',
        context: {
          element: shared.elementMap[3],
          builder: { pages: [page, shared] },
          dataSource,
        },
        providers: ['page_parameter'],
      })
      expect(preview('page_parameter.city').text()).toBe('Paris')
    }
  )

  test('tracks the selected element when it moves into a header and back', async () => {
    const page = editorPage(1, [
      element(1, 'input_text', 'Address'),
      element(3, 'heading'),
    ])
    const target = page.elementMap[3]
    const shared = editorPage(2, [element(4, 'header')], { shared: true })
    const wrapper = await openEditor({
      page,
      context: { element: target, builder: { pages: [page, shared] } },
      providers: ['form_data'],
      formula: "get('form_data.1')",
    })
    expect(row('form_data.1').text()).toContain('Address')

    target.page_id = shared.id
    await nextTick()
    expect(testApp.body.find('[data-node-path="form_data.1"]').exists()).toBe(
      false
    )
    expect(testApp.body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.inputShared'
    )

    target.page_id = page.id
    await nextTick()
    expect(row('form_data.1').text()).toContain('Address')
    expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test.each([
    ['header', 'heading', 'form_data.1', 'inputShared'],
    ['footer', 'heading', 'page_parameter.city', 'parameterShared'],
    ['header', 'button', 'page_parameter.id', 'parameterShared'],
    ['footer', 'button', 'form_data.2', 'inputShared'],
  ])(
    'limits %s %s expressions to shared data',
    async (place, type, path, reason) => {
      const target = element(3, type)
      const page = editorPage(
        2,
        [element(4, place), element(2, 'input_text', 'Shared name'), target],
        {
          shared: true,
          parentMap: { 3: 4, 2: 4 },
          formData: { 2: { value: 'Shared value' } },
        }
      )
      const currentPage = editorPage(
        1,
        [element(1, 'input_text', 'Local name')],
        {
          path_params: [{ type: 'numeric', name: 'id' }],
          query_params: [{ type: 'text', name: 'city' }],
        }
      )
      const wrapper = await openEditor({
        page,
        currentPage,
        context: {
          element: target,
          workflowAction: type === 'button' ? { event: 'click' } : undefined,
        },
        providers: ['form_data', 'page_parameter'],
        formula: `get('${path}')`,
      })
      const body = testApp.body
      expect(body.get('.formula-input-error-context').text()).toContain(
        `dataRestrictions.${reason}`
      )
      expect(body.find('[data-node-path]').exists()).toBe(false)
      expect(body.html()).not.toContain('Shared value')
      const panel = await seeWhy(4)
      expect(panel.text()).toContain(`dataRestrictions.${place}`)
      for (const name of ['Local name', 'Shared name', 'id', 'city']) {
        expect(panel.text()).toContain(name)
      }
      expect(panel.text()).not.toContain('Other page')
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test.each([
    [{ dataSource: { id: 8, name: 'Orders' } }, 'inputSource'],
    [{ expressionLocation: 'optionSuffix' }, 'inputOptionSuffix'],
  ])(
    'prefers the expression context over shared page scope for %s',
    async (context, reason) => {
      const target = element(3, 'record_selector', 'Customer')
      const page = editorPage(2, [target], { shared: true })
      const currentPage = editorPage(1, [
        element(1, 'input_text', 'Address'),
        {
          ...element(2, 'input_text'),
          label: { formula: "get('form_data.1')" },
        },
      ])
      const wrapper = await openEditor({
        page,
        currentPage,
        context: { element: target, ...context },
        providers: ['page_parameter'],
        formula: "get('form_data.1')",
      })
      expect(testApp.body.get('.formula-input-error-context').text()).toContain(
        `dataRestrictions.${reason}`
      )
      const panel = await seeWhy(3)
      expect(panel.get('[tabindex="0"]').attributes('aria-label')).toBe(
        `dataRestrictions.${reason}`
      )
      expect(panel.text()).toContain('Address')
      expect(panel.text()).toContain('Customer')
      expect(panel.text()).toContain('elementType.inputText')
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test('distinguishes a later input from a sibling Repeat in a form label or default', async () => {
    const target = element(3, 'input_text', 'Selected', [10, 11])
    const page = editorPage(1, [
      element(1, 'repeat'),
      element(6, 'input_text', 'Sibling', [1]),
      element(10, 'repeat'),
      element(2, 'input_text', 'Ancestor', [10]),
      element(11, 'repeat', undefined, [10]),
      target,
      element(4, 'input_text', 'Name', [10, 11]),
      element(5, 'input_text', 'Name', [10, 11]),
      element(12, 'repeat', undefined, [10]),
      element(7, 'input_text', 'Outside', [10, 12]),
    ])
    const wrapper = await openEditor({
      page,
      context: { element: target, dataScope: DATA_SCOPES.PRECEDING_FORM_DATA },
      providers: ['form_data'],
      formula: "get('form_data.4')",
    })
    expect(testApp.body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.inputOrder'
    )
    expect(row('form_data.2').text()).toContain('Ancestor')
    expect(testApp.body.find('[data-node-path="form_data.6"]').exists()).toBe(
      false
    )
    const panel = await seeWhy(5)
    expect(panel.text()).toContain('dataRestrictions.element')
    expect(
      panel.findAll('[tabindex="0"]').map((tag) => tag.attributes('aria-label'))
    ).toEqual([
      'dataRestrictions.inputRepeat',
      'dataRestrictions.inputSelf',
      'dataRestrictions.inputOrder',
      'dataRestrictions.inputRepeat',
    ])
    expect(
      panel
        .findAll('.node-explorer-restrictions__item')
        .map((item) => item.text())
    ).toEqual(['Sibling', 'Selected', 'Name', 'Name', 'Outside'])
    await panel.get('.node-explorer-restrictions__back').trigger('click')
    const [later] = page.orderedElements.splice(6, 1)
    page.orderedElements.splice(5, 0, later)
    await nextTick()
    expect(row('form_data.4').text()).toContain('Name')
    expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test.each([1, 2])(
    'explains why input 2 cannot control the visibility of element %s but can be submitted',
    async (id) => {
      const form = element(1, 'form_container')
      const input = element(2, 'input_text', 'Address')
      const page = editorPage(1, [form, input], {
        graph: { 0: 1, 1: { children: { '': [2] } }, 2: {} },
        formData: { 2: { value: 'Brussels' } },
      })
      const wrapper = await openEditor({
        page,
        context: {
          element: page.elementMap[id],
          expressionLocation: 'visibility',
          dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
        },
        providers: ['form_data'],
        formula: "get('form_data.2')",
      })
      expect(testApp.body.get('.formula-input-error-context').text()).toContain(
        'dataRestrictions.inputVisibility'
      )
      expect(testApp.body.find('[data-node-path="form_data.2"]').exists()).toBe(
        false
      )
      const panel = await seeWhy(1)
      expect(panel.text()).toContain('Address')
      await panel.get('.node-explorer-restrictions__back').trigger('click')
      await wrapper.setProps({
        applicationContextAdditions: {
          element: form,
          expressionLocation: undefined,
          workflowAction: { event: 'submit' },
          dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
        },
      })
      expect(testApp.body.find('.node-explorer__restrictions').exists()).toBe(
        false
      )
      expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
      expect(preview('form_data.2').text()).toBe('Brussels')
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test('only explains an out-of-scope current record when this page has a Repeat or Table', async () => {
    const target = element(3, 'heading')
    const page = editorPage(1, [element(2, 'record_selector'), target])
    const wrapper = await openEditor({
      page,
      context: { element: target },
      providers: ['current_record'],
      formula: "get('current_record.field_1')",
    })
    expect(testApp.body.find('.node-explorer__restrictions').exists()).toBe(
      false
    )
    page.orderedElements.push(element(4, 'table'), element(5, 'repeat'))
    await nextTick()
    expect(testApp.body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.recordOutside'
    )
    const panel = await seeWhy(1)
    expect(panel.get('.node-explorer-restrictions__item').text()).toBe(
      'currentRecordDataProviderType.chipSourceName'
    )
    expect(wrapper.get('.get-formula-component').text()).toContain('field_1')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test.each(['table', 'repeat'])(
    'requires the inner %s binding and accepts a bound empty list',
    async (type) => {
      const outer = { ...element(1, 'repeat'), data_source_id: 8 }
      const inner = {
        ...element(2, type),
        data_source_id: null,
        schema_property: '',
      }
      const page = editorPage(1, [outer, inner], {
        parentMap: { 2: 1 },
        dataSources: [
          {
            id: 8,
            type: 'local_baserow_list_rows',
            name: 'Orders',
            schema: {
              type: 'array',
              items: {
                type: 'object',
                properties: {
                  order: { type: 'string', title: 'Order' },
                  lines: {
                    title: 'Lines',
                    type: 'array',
                    items: {
                      type: 'object',
                      properties: { sku: { type: 'string', title: 'SKU' } },
                    },
                  },
                },
              },
            },
          },
        ],
      })
      const wrapper = await openEditor({
        page,
        context: {
          element: page.elementMap[2],
          dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
        },
        providers: ['current_record'],
        formula: "get('current_record.sku')",
      })
      const body = testApp.body
      expect(body.get('.formula-input-error-context').text()).toContain(
        'dataRestrictions.recordUnbound'
      )
      expect(
        body.find('[data-node-path="current_record.order"]').exists()
      ).toBe(false)
      const panel = await seeWhy(1)
      expect(panel.get('[tabindex="0"]').attributes('aria-label')).toBe(
        'dataRestrictions.recordUnbound'
      )
      await panel.get('.node-explorer-restrictions__back').trigger('click')
      page.elementMap[2].schema_property = 'deleted'
      await nextTick()
      expect(body.get('.formula-input-error-context').text()).toContain(
        'dataRestrictions.recordUnbound'
      )
      expect(body.get('.node-explorer__restrictions').text()).toContain(
        'nodeExplorer.unavailableCount - 1'
      )
      page.elementMap[2].schema_property = 'lines'
      await nextTick()
      expect(row('current_record.sku').text()).toContain('SKU')
      expect(preview('current_record.sku').exists()).toBe(false)
      expect(preview('current_record.__idx__').exists()).toBe(false)
      expect(body.find('.node-explorer__restrictions').exists()).toBe(false)
      expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
      expect(wrapper.emitted('input')).toBeUndefined()
    }
  )

  test('explains a shared-area input in a page expression without reading its dynamic label', async () => {
    const target = element(3, 'heading')
    const page = editorPage(1, [target])
    const shared = editorPage(
      2,
      [
        {
          ...element(1, 'input_text'),
          label: { formula: "get('form_data.2')" },
        },
        element(2, 'input_text', 'Address'),
      ],
      { shared: true }
    )
    const wrapper = await openEditor({
      page,
      context: { element: target, builder: { pages: [page, shared] } },
      providers: ['form_data'],
      formula: "get('form_data.1')",
    })
    expect(testApp.body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.sharedInput'
    )
    const panel = await seeWhy(2)
    expect(panel.text()).toContain('elementType.inputText')
    expect(panel.text()).toContain('Address')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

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

  test('previews loaded fields on demand and inserts the reference', async () => {
    let reads = 0
    const { wrapper, page } = await mountCustomers({
      results: [
        {
          get Name() {
            reads++
            return 'Alice'
          },
        },
      ],
    })
    expect(reads).toBe(0)
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    await row('data_source.8').trigger('click')
    await row('data_source.8.*').trigger('click')
    expect(preview('data_source.8.*.field_1').exists()).toBe(false)
    expect(reads).toBe(0)

    await row('data_source.8.0').trigger('click')
    const field = 'data_source.8.0.field_1'
    expect(preview(field).text()).toBe('Alice')
    page.contents[8].results[0] = { Name: 'A'.repeat(700) }
    await nextTick()
    expect(preview(field).attributes('title')).toBe('A'.repeat(500) + '…')
    expect(wrapper.emitted('input')).toBeUndefined()
    await row(field).trigger('click')
    await flushPromises()
    expect(wrapper.emitted('input').at(-1)[0].formula).toBe(
      "get('data_source.8.0.field_1')"
    )
  })

  test('distinguishes a total from a loaded count and allows unloaded indexes', async () => {
    const { wrapper, page } = await mountCustomers({
      results: Array(20).fill({ Name: 'Alice' }),
      total_count: 10000,
      has_next_page: true,
    })
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    const source = 'data_source.8'
    expect(preview(source).text()).toBe('dataExplorerNode.itemCount - 10,000')
    page.contents[8] = { results: [{ Name: 'Alice' }], has_next_page: true }
    await nextTick()
    expect(preview(source).text()).toBe('dataExplorerNode.loadedItemCount - 1')
    await row(source).trigger('click')
    await testApp.body
      .get('.node-explorer-content__array-node-more')
      .trigger('click')
    await row('data_source.8.9').trigger('click')
    expect(preview('data_source.8.9.field_1').exists()).toBe(false)
    await row('data_source.8.9.field_1').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('input').at(-1)[0].formula).toBe(
      "get('data_source.8.9.field_1')"
    )
  })

  test('retains expanded indexes, scroll and search focus while the source reloads', async () => {
    const { wrapper, page } = await mountCustomers({ results: [] })
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    await row('data_source.8').trigger('click')
    for (let i = 0; i < 3; i++) {
      await testApp.body
        .get('.node-explorer-content__array-node-more')
        .trigger('click')
    }
    await row('data_source.8.20').trigger('click')
    const viewport = () => testApp.body.get('.node-explorer-tab__scrollable')
    viewport().element.scrollTop = 320
    await viewport().trigger('scroll')
    const search = testApp.body.get('.select__search-input').element
    await testApp.body.get('.select__search-input').trigger('mousedown')
    search.focus()
    await nextTick()

    page._.dataSourceContentLoading = true
    await nextTick()
    expect(document.activeElement).toBe(search)
    page.contents[8] = { results: Array(21).fill({ Name: 'Alice' }) }
    page._.dataSourceContentLoading = false
    await nextTick()

    expect(document.activeElement).toBe(search)
    expect(viewport().element.scrollTop).toBe(320)
    expect(preview('data_source.8.20.field_1').text()).toBe('Alice')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('follows simulated parameters and a change of editor page', async () => {
    const page = reactive({
      id: 1,
      _: {},
      path_params: [{ type: 'numeric', name: 'id' }],
      query_params: [{ type: 'text', name: 'city' }],
      parameters: { id: 0, city: null },
    })
    const other = { ...page, id: 2, parameters: { id: 12, city: 'Paris' } }
    const builder = { pages: [page, other] }
    const wrapper = await mountExplorer({ builder, page }, ['page_parameter'])
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    expect(preview('page_parameter.id').text()).toBe('0')
    expect(preview('page_parameter.city').text()).toBe(
      'dataExplorerNode.emptyValue'
    )
    await testApp.store.dispatch('pageParameter/setParameter', {
      page,
      name: 'city',
      value: 'Brussels',
    })
    await nextTick()
    expect(preview('page_parameter.city').text()).toBe('Brussels')

    await wrapper.setProps({ applicationContextAdditions: { page: other } })
    expect(preview('page_parameter.city').text()).toBe('Paris')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('shows only offered fields of the current preview user', async () => {
    const page = { id: 1, _: {} }
    const builder = reactive({
      pages: [page],
      userSourceUser: {
        authenticated: true,
        user: { username: 'Alice', user_source_uid: 'private-id' },
      },
    })
    const wrapper = await mountExplorer({ builder, page }, ['user'])
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    expect(preview('user.username').text()).toBe('Alice')
    expect(testApp.body.html()).not.toContain('private-id')
    const provider = testApp.getRegistry().get('builderDataProvider', 'user')
    expect(
      provider.getSampleValue({ builder }, ['user_source_uid'])
    ).toBeUndefined()
    builder.userSourceUser.user = { username: 'Bob' }
    await nextTick()
    expect(preview('user.username').text()).toBe('Bob')
    builder.userSourceUser.authenticated = false
    await nextTick()
    expect(preview('user.is_authenticated').text()).toBe('false')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('previews a single input without reading a password or changing the expression', async () => {
    const input = {
      id: 1,
      page_id: 1,
      type: 'input_text',
      label: { formula: "get('form_data.2')" },
      _: { elementNamespacePath: [] },
    }
    const password = {
      ...input,
      id: 2,
      input_type: 'password',
      label: { formula: "'Password'" },
    }
    const element = { id: 3, type: 'button', _: { elementNamespacePath: [] } }
    let passwordReads = 0
    const page = reactive({
      id: 1,
      _: {},
      orderedElements: [input, password, element],
      elementMap: { 1: input, 2: password, 3: element },
      formData: {
        1: { value: 'Ada' },
        2: {
          get value() {
            passwordReads++
            return 'secret-sentinel'
          },
        },
      },
    })
    const wrapper = await mountExplorer(
      { builder: { pages: [page] }, page, element },
      ['form_data'],
      "get('form_data.1')"
    )
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    expect(row('form_data.2').text()).toContain('Password')
    expect(preview('form_data.1').text()).toBe('Ada')
    expect(preview('form_data.2').exists()).toBe(false)
    expect(wrapper.get('.get-formula-component__leaf').text()).toBe(
      'elementType.inputText'
    )
    expect(passwordReads).toBe(0)
    expect(testApp.body.html()).not.toContain('secret-sentinel')

    await testApp.store.dispatch('formData/setFormData', {
      page,
      uniqueElementId: '1',
      payload: { value: null },
    })
    await nextTick()
    expect(preview('form_data.1').text()).toBe('dataExplorerNode.emptyValue')
    await testApp.store.dispatch('formData/removeFormData', {
      page,
      uniqueElementId: '1',
    })
    await nextTick()
    expect(preview('form_data.1').exists()).toBe(false)
    expect(wrapper.emitted('input')).toBeUndefined()
    await row('form_data.2').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('input').at(-1)[0].formula).toBe(
      "concat(get('form_data.2'), get('form_data.1'))"
    )
    expect(passwordReads).toBe(0)
  })

  const action = (id, type, options = {}) => ({
    id,
    element_id: 3,
    type,
    order: id,
    event: 'click',
    ...options,
  })

  const rowAction = (id, type, options = {}) =>
    action(id, type, {
      service: {
        type: `local_baserow_${type}`,
        schema: {
          type: 'object',
          properties: { field_1: { title: 'Name', type: 'string' } },
        },
      },
      ...options,
    })

  test('hides Delete row results even when the service has a table schema', async () => {
    const target = element(3, 'button')
    const deletion = rowAction(1, 'delete_row')
    const readSample = vi.fn(() => ({ data: { Name: 'Deleted' } }))
    Object.defineProperty(deletion.service, 'sample_data', { get: readSample })
    const page = editorPage(1, [target], {
      workflowActions: [deletion, rowAction(2, 'update_row')],
    })
    const wrapper = await openEditor({
      page,
      context: { element: target, workflowAction: page.workflowActions[1] },
      providers: ['previous_action'],
      formula: "get('previous_action.1.field_1')",
    })
    const body = testApp.body
    expect(body.find('[data-node-path="previous_action.1"]').exists()).toBe(
      false
    )
    expect(body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.actionNoOutput'
    )
    expect(wrapper.get('.get-formula-component').text()).toContain(
      'serviceType.localBaserowDeleteRow'
    )
    expect(readSample).not.toHaveBeenCalled()
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('qualifies reorder advice for a workflow whose published response is unknown', async () => {
    const target = element(3, 'button')
    const page = editorPage(1, [target], {
      workflowActions: [
        rowAction(1, 'update_row'),
        rowAction(2, 'create_row'),
        action(3, 'start_workflow', {
          service: { type: 'start_workflow', workflow_id: 7 },
        }),
      ],
    })
    const wrapper = await openEditor({
      page,
      context: { element: target, workflowAction: page.workflowActions[0] },
      providers: ['previous_action'],
      formula: "get('previous_action.3.body')",
    })
    expect(testApp.body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.workflowOrder'
    )
    const panel = await seeWhy(3)
    expect(
      panel.findAll('[tabindex="0"]').map((tag) => tag.attributes('aria-label'))
    ).toEqual([
      'dataRestrictions.actionSelf',
      'dataRestrictions.actionOrder',
      'dataRestrictions.workflowOrder',
    ])
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('diagnoses later actions and clears the error after a move without saving', async () => {
    const target = element(3, 'button')
    const page = editorPage(1, [target], {
      workflowActions: [
        rowAction(1, 'create_row'),
        rowAction(2, 'update_row'),
        rowAction(3, 'create_row'),
        rowAction(4, 'create_row'),
        rowAction(5, 'create_row', { element_id: 4 }),
      ],
    })
    const wrapper = await openEditor({
      page,
      context: { element: target, workflowAction: page.workflowActions[1] },
      providers: ['previous_action'],
      formula: "get('previous_action.3.field_1')",
    })
    const body = testApp.body
    expect(body.get('.formula-input-error-context').text()).toContain(
      'dataRestrictions.actionOrder'
    )
    expect(row('previous_action.1').text()).toContain(
      'dataProviderType.requiresTesting'
    )
    const panel = await seeWhy(3)
    expect(panel.get('.node-explorer-restrictions__location').text()).toBe(
      'dataRestrictions.action'
    )
    expect(
      panel.findAll('[tabindex="0"]').map((tag) => tag.attributes('aria-label'))
    ).toEqual(['dataRestrictions.actionSelf', 'dataRestrictions.actionOrder'])
    expect(
      panel
        .findAll('.node-explorer-restrictions__item')
        .map((item) => item.text())
    ).toEqual([
      'serviceType.localBaserowUpdateRow',
      'serviceType.localBaserowCreateRow',
      'serviceType.localBaserowCreateRow',
    ])
    await panel.get('.node-explorer-restrictions__back').trigger('click')
    await testApp.store.dispatch('builderWorkflowAction/forceOrder', {
      page,
      elementId: target.id,
      order: [1, 3, 2, 4],
    })
    await nextTick()
    expect(wrapper.find('.formula-input-field--error').exists()).toBe(false)
    expect(wrapper.get('.get-formula-component').classes()).not.toContain(
      'get-formula-component--error'
    )
    expect(row('previous_action.3').text()).toContain(
      'dataProviderType.requiresTesting'
    )
    expect(body.get('.node-explorer__restrictions').text()).toContain(
      'nodeExplorer.unavailableCount - 2'
    )
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('names other table events and never suggests reordering actions without output', async ({
    onTestFinished,
  }) => {
    const target = element(3, 'table')
    target.fields = ['Pay', 'Ship', 'Cancel'].map((name) => ({
      type: 'button',
      uid: name.toLowerCase(),
      name,
    }))
    const page = editorPage(1, [target], {
      workflowActions: [
        rowAction(1, 'create_row', { event: 'ship_click' }),
        rowAction(2, 'update_row', { event: 'pay_click' }),
        rowAction(3, 'create_row', { event: 'ship_click' }),
        rowAction(4, 'create_row', { event: 'cancel_click' }),
        action(5, 'notification', { event: 'pay_click' }),
        action(6, 'open_page', { event: 'pay_click' }),
        action(7, 'logout', { event: 'pay_click' }),
        action(8, 'refresh_data_source', { event: 'pay_click' }),
        action(9, 'close_modal', { event: 'pay_click' }),
      ],
    })
    // Keep event labels visible in the test translations.
    const { $i18n } = testApp.nuxtApp
    const translate = $i18n.t
    const translation = vi
      .spyOn($i18n, 't')
      .mockImplementation((key, args) =>
        key === 'dataRestrictions.actionEvent'
          ? args.event
          : translate(key, args)
      )
    onTestFinished(() => translation.mockRestore())
    const wrapper = await openEditor({
      page,
      context: { element: target, workflowAction: page.workflowActions[1] },
      providers: ['previous_action'],
      formula: "get('previous_action.3.field_1')",
    })
    const body = testApp.body
    expect(body.get('.formula-input-error-context').text()).toContain(
      'eventTypes.clickLabel - Ship'
    )
    expect(body.find('[data-node-path]').exists()).toBe(false)
    const panel = await seeWhy(9)
    expect(
      panel.findAll('[tabindex="0"]').map((tag) => tag.attributes('aria-label'))
    ).toEqual([
      'eventTypes.clickLabel - Ship',
      'dataRestrictions.actionSelf',
      'eventTypes.clickLabel - Cancel',
      'dataRestrictions.actionNoOutput',
    ])
    await panel.get('.node-explorer-restrictions__back').trigger('click')
    await flushPromises()
    const search = body.get('.select__search-input')
    search.element.focus()
    vi.useFakeTimers()
    await search.setValue('openPage')
    await vi.advanceTimersByTimeAsync(300)
    const matches = body.get('.node-explorer-tab__unavailable')
    expect(matches.text()).toContain('workflowActionTypes.openPageLabel')
    expect(matches.text()).toContain('dataRestrictions.actionNoOutput')
    expect(wrapper.emitted('input')).toBeUndefined()
  })

  test('offers an untested CSV action as a hint without a selectable path or preview', async () => {
    const action = {
      id: 2,
      element_id: 3,
      event: 'click',
      order: 2,
      type: 'notification',
    }
    let reads = 0
    const previous = {
      ...action,
      id: 1,
      order: 1,
      type: 'csv_file_reader',
      service: {
        type: 'csv_file_reader',
        schema: null,
        get sample_data() {
          reads++
          return null
        },
      },
    }
    const page = reactive({ id: 1, _: {}, workflowActions: [previous, action] })
    const wrapper = await mountExplorer(
      {
        builder: { pages: [page] },
        page,
        element: { id: 3 },
        workflowAction: action,
      },
      ['previous_action']
    )
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    const hint = testApp.body.get('.node-explorer-content__hint')
    expect(hint.text()).toBe('dataProviderType.requiresTesting')
    expect(testApp.body.text()).toContain('serviceType.coreCSVFileReader')
    expect(
      testApp.body.find('[data-node-path="previous_action.1"]').exists()
    ).toBe(false)
    await hint.trigger('click')
    expect(wrapper.emitted('input')).toBeUndefined()
    expect(reads).toBe(0)
  })

  test('labels previous action test examples and keeps their fields selectable without a sample', async () => {
    const action = {
      id: 2,
      element_id: 3,
      event: 'click',
      order: 2,
      type: 'notification',
    }
    const previous = {
      ...action,
      id: 1,
      order: 1,
      type: 'create_row',
      service: {
        type: 'local_baserow_create_row',
        schema: {
          type: 'object',
          properties: {
            field_1: { title: 'Name', type: 'string' },
            field_2: { title: 'Active', type: 'boolean' },
            field_3: { title: 'Amount', type: 'number' },
          },
        },
      },
    }
    const page = reactive({ id: 1, _: {}, workflowActions: [previous, action] })
    const wrapper = await mountExplorer(
      {
        builder: { pages: [page] },
        page,
        element: { id: 3 },
        workflowAction: action,
      },
      ['previous_action']
    )
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    const heading = 'previous_action.1'
    const hint = () => row(heading).find('.node-explorer-content__hint')
    expect(hint().text()).toBe('dataProviderType.requiresTesting')
    await row(heading).trigger('click')
    expect(preview(heading + '.field_1').exists()).toBe(false)
    const search = testApp.body.get('.select__search-input').element
    search.focus()
    const service = page.workflowActions[0].service
    service.sample_data = { data: { Name: 'Alice', Active: false, Amount: 0 } }
    await nextTick()
    expect(hint().exists()).toBe(false)
    expect(preview(heading).text()).toContain('dataProviderType.testExample')
    expect(preview(heading).text()).toContain('dataExplorerNode.fieldCount - 3')
    expect(preview(heading + '.field_1').text()).toBe('Alice')
    expect(preview(heading + '.field_2').text()).toBe('false')
    expect(preview(heading + '.field_3').text()).toBe('0')
    expect(document.activeElement).toBe(search)
    service.sample_data.data.Name = 'Example'
    await nextTick()
    expect(hint().text()).toBe('dataProviderType.requiresTesting')
    expect(preview(heading + '.field_2').exists()).toBe(false)
    // Exhausting the inspection budget does not mean this action was untested.
    const emptyFields = Array.from({ length: 63 }, (_, i) => [i, null])
    service.sample_data = {
      data: { ...Object.fromEntries(emptyFields), Name: 'Alice' },
    }
    await nextTick()
    expect(hint().exists()).toBe(false)
    expect(preview(heading + '.field_1').text()).toBe('Alice')
    service.sample_data = { _error: 'Failure', data: { Name: 'Error body' } }
    await nextTick()
    expect(hint().text()).toBe('dataProviderType.requiresTesting')
    expect(preview(heading + '.field_1').exists()).toBe(false)
    expect(wrapper.emitted('input')).toBeUndefined()
    await row(heading + '.field_1').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('input').at(-1)[0].formula).toBe(
      "get('previous_action.1.field_1')"
    )
  })

  test('emits the value with the picked format right away', async () => {
    const wrapper = await mountInput({ formula: "'Name'", mode: 'simple' })

    formulaInput(wrapper).vm.$emit('update:format', 'markdown')

    const value = { formula: "'Name'", mode: 'simple', format: 'markdown' }
    expect(wrapper.emitted('input').at(-1)).toEqual([value])
    expect(wrapper.emitted('update:modelValue').at(-1)).toEqual([value])
  })

  test('leaves the format key out when plain is picked', async () => {
    const wrapper = await mountInput({
      formula: "'Name'",
      mode: 'simple',
      format: 'markdown',
    })

    formulaInput(wrapper).vm.$emit('update:format', 'plain')

    const [value] = wrapper.emitted('input').at(-1)
    expect(value).toEqual({ formula: "'Name'", mode: 'simple' })
    expect(value).not.toHaveProperty('format')
  })

  test('keeps the format when the formula changes', async () => {
    const wrapper = await mountInput({
      formula: "'Name'",
      mode: 'simple',
      format: 'markdown',
    })

    formulaInput(wrapper).vm.$emit('input', "'**Name**'")

    expect(wrapper.emitted('input').at(-1)).toEqual([
      { formula: "'**Name**'", mode: 'simple', format: 'markdown' },
    ])
  })

  test('follows the format of the value', async () => {
    const wrapper = await mountInput({
      formula: "'Name'",
      mode: 'simple',
      format: 'markdown',
    })
    expect(formulaInput(wrapper).props('format')).toBe('markdown')

    // A value that lost its key went back to plain.
    await wrapper.setProps({ value: { formula: "'Name'", mode: 'simple' } })

    expect(formulaInput(wrapper).props('format')).toBe('plain')
  })

  test('passes the allowed formats on to the formula input', async () => {
    const wrapper = await mountInput(
      { formula: "'Name'", mode: 'simple' },
      { allowedFormats: ['plain', 'markdown'] }
    )

    expect(formulaInput(wrapper).props('allowedFormats')).toEqual([
      'plain',
      'markdown',
    ])
  })
})
