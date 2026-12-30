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

  test.each([
    ['csv_file_reader', 'serviceType.coreCSVFileReader'],
    ['xls_file_reader', 'serviceType.coreXLSFileReader'],
    ['code', 'serviceType.coreCode'],
  ])('untested %s only shows a testing hint', async (type, label) => {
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
      type,
      service: {
        type,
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
    expect(testApp.body.text()).toContain(label)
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
