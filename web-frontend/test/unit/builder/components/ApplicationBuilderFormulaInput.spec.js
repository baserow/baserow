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
