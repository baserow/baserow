import { vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'
import ApplicationBuilderFormulaInput from '@baserow/modules/builder/components/ApplicationBuilderFormulaInput.vue'

describe('ApplicationBuilderFormulaInput restrictions', () => {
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
})
