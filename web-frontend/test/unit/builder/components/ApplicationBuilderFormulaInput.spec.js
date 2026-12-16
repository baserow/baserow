import { vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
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

  const mountExplorer = (context, dataProvidersAllowed) =>
    testApp.mount(ApplicationBuilderFormulaInput, {
      props: { value: { formula: '', mode: 'simple' }, dataProvidersAllowed },
      global: {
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

  const mountSourceEditor = async ({ shared = false, formula = '' } = {}) => {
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

  test.each(['pointer', 'keyboard'])(
    'Back keeps the explorer open when activated by %s',
    async (activation) => {
      await mountSourceEditor()
      const body = testApp.body
      const why = body.get('.node-explorer__restrictions button')
      await why.trigger('click')
      const back = body.get('.node-explorer-restrictions__back')

      // Browsers can flush Vue's update between the button and body listeners.
      // Synthetic events run both synchronously, so reproduce the unmount here.
      back.element.addEventListener('click', () => back.element.remove(), {
        once: true,
      })
      if (activation === 'pointer') {
        await back.trigger('mousedown')
        await back.trigger('mouseup')
      }
      await back.trigger('click', { detail: activation === 'pointer' ? 1 : 0 })
      await nextTick()
      expect(document.activeElement).toBe(why.element)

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
      label: { formula: "'Name'" },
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
      ['form_data']
    )
    await wrapper.get('.formula-input-field__editor').trigger('click')
    await flushPromises()
    expect(preview('form_data.1').text()).toBe('Ada')
    expect(preview('form_data.2').exists()).toBe(false)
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
      "get('form_data.2')"
    )
    expect(passwordReads).toBe(0)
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
