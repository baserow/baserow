import { reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import resolveFormulaMixin from '@baserow/modules/builder/mixins/resolveFormula'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import HeadingElement from '@baserow/modules/builder/components/elements/components/HeadingElement.vue'
import GeneralSidePanel from '@baserow/modules/builder/components/page/sidePanels/GeneralSidePanel.vue'
import FormContainerElement from '@baserow/modules/builder/components/elements/components/FormContainerElement.vue'
import FormContainerElementForm from '@baserow/modules/builder/components/elements/components/forms/general/FormContainerElementForm.vue'
import ApplicationBuilderFormulaInput from '@baserow/modules/builder/components/ApplicationBuilderFormulaInput.vue'
import FormulaInputField from '@baserow/modules/core/components/formula/FormulaInputField.vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'
import { isFormulaValid } from '@baserow/modules/core/formula'
import { RuntimeFunctionCollection } from '@baserow/modules/core/functionCollection'
import TableElement from '@baserow/modules/builder/components/elements/components/TableElement'
import RecordSelectorElement from '@baserow/modules/builder/components/elements/components/RecordSelectorElement'

describe('Builder data provider types', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('formula context explorer supports CSV sources without context metadata', () => {
    const page = {
      id: 1,
      dataSources: [{ id: 1, type: 'csv_file_reader', schema: null }],
    }
    const builder = { pages: [page, { id: 2, shared: true, dataSources: [] }] }
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'data_source_context')
    expect(provider.getNodes({ builder, page })).toMatchSnapshot()
  })

  test('previous action provider resolves list workflow action results', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'previous_action')

    const workflowAction = {
      id: 10,
      type: 'csv_file_reader',
      service: {
        id: 20,
        type: 'csv_file_reader',
        schema: {
          items: {
            properties: {
              Email: { title: 'Email' },
            },
          },
        },
      },
    }
    const page = { id: 1, workflowActions: [workflowAction] }
    const applicationContext = {
      page,
      previousActionResults: {
        10: {
          results: [{ Email: 'a@example.com' }, { Email: 'b@example.com' }],
          has_next_page: false,
        },
      },
    }

    expect(dataProvider.getDataChunk(applicationContext, ['10'])).toEqual([
      { Email: 'a@example.com' },
      { Email: 'b@example.com' },
    ])
    expect(dataProvider.getDataChunk(applicationContext, ['10', '1'])).toEqual({
      Email: 'b@example.com',
    })
    expect(
      dataProvider.getDataChunk(applicationContext, ['10', '*', 'Email'])
    ).toEqual(['a@example.com', 'b@example.com'])
  })

  test('previous action provider exposes list workflow action schemas', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'previous_action')

    const previousWorkflowAction = {
      id: 10,
      type: 'csv_file_reader',
      event: 'click',
      element_id: 100,
      order: 1,
      service: {
        id: 20,
        type: 'csv_file_reader',
        schema: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              Email: { title: 'Email', type: 'string' },
            },
          },
        },
      },
    }
    const currentWorkflowAction = {
      id: 11,
      type: 'notification',
      event: 'click',
      element_id: 100,
      order: 2,
    }
    const page = {
      id: 1,
      workflowActions: [previousWorkflowAction, currentWorkflowAction],
    }
    const applicationContext = {
      page,
      element: { id: 100 },
      workflowAction: currentWorkflowAction,
    }

    expect(dataProvider.getDataSchema(applicationContext)).toEqual({
      type: 'object',
      properties: {
        10: {
          title: 'serviceType.coreCSVFileReader ',
          type: 'array',
          items: {
            type: 'object',
            properties: {
              Email: { title: 'Email', type: 'string' },
            },
          },
        },
      },
    })
  })

  /** Build a reactive form with child inputs shared by scope regression tests. */
  const formContainerPage = () => {
    const formContainer = {
      id: 2,
      type: 'form_container',
      page_id: 1,
      _: { elementNamespacePath: [] },
    }
    const nameInput = {
      id: 3,
      type: 'input_text',
      page_id: 1,
      _: { elementNamespacePath: [] },
      label: { formula: "'Name'" },
      default_value: { formula: '' },
      placeholder: { formula: '' },
    }
    const emailInput = {
      id: 4,
      type: 'input_text',
      page_id: 1,
      _: { elementNamespacePath: [] },
      label: { formula: "'Email'" },
      default_value: { formula: '' },
      placeholder: { formula: '' },
    }
    const page = reactive({
      id: 1,
      _: { dataSourceLoading: false, dataSourceContentLoading: false },
      elementMap: { 2: formContainer, 3: nameInput, 4: emailInput },
      orderedElements: [formContainer, nameInput, emailInput],
      workflowActions: [
        {
          id: 1,
          element_id: 2,
          event: 'submit',
          type: 'notification',
          title: { formula: "'Submitted'" },
        },
      ],
      graph: {
        0: 2,
        2: { children: { '': [3] } },
        3: { next: { '': [4] } },
        4: {},
      },
      formData: {
        3: { value: 'Ada', isValid: true, touched: true },
        4: { value: 'ada@example.com', isValid: true, touched: true },
      },
    })
    return {
      builder: { id: 1, pages: [page] },
      workspace: {},
      page,
      element: formContainer,
    }
  }

  test('form data provider dispatches the inputs of a submitted form', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const applicationContext = formContainerPage()

    expect(dataProvider.getDataContent(applicationContext)).toEqual({
      3: 'Ada',
      4: 'ada@example.com',
    })
    expect(dataProvider.getActionDispatchContext(applicationContext)).toEqual([
      { 3: 'Ada', 4: 'ada@example.com' },
      {},
    ])
  })

  /** Add a shared page holding a form with two inputs inside a header. */
  const addSharedHeaderForm = (builder) => {
    const header = {
      id: 20,
      type: 'header',
      page_id: 2,
      _: { elementNamespacePath: [] },
    }
    const formContainer = {
      id: 21,
      type: 'form_container',
      page_id: 2,
      _: { elementNamespacePath: [] },
    }
    const firstNameInput = {
      id: 22,
      type: 'input_text',
      page_id: 2,
      _: { elementNamespacePath: [] },
      label: { formula: "'First name'" },
      default_value: { formula: '' },
      placeholder: { formula: '' },
    }
    const lastNameInput = {
      id: 23,
      type: 'input_text',
      page_id: 2,
      _: { elementNamespacePath: [] },
      label: { formula: "'Last name'" },
      default_value: { formula: '' },
      placeholder: { formula: '' },
    }
    const sharedPage = reactive({
      id: 2,
      shared: true,
      dataSources: [],
      workflowActions: [],
      elementMap: {
        20: header,
        21: formContainer,
        22: firstNameInput,
        23: lastNameInput,
      },
      orderedElements: [header, formContainer, firstNameInput, lastNameInput],
      graph: {
        0: 20,
        20: { children: { '': [21] } },
        21: { children: { '': [22] } },
        22: { next: { '': [23] } },
        23: {},
      },
      formData: {
        22: { value: 'Grace', isValid: true, touched: true },
        23: { value: 'Hopper', isValid: true, touched: true },
      },
    })
    builder.pages.push(sharedPage)
    return sharedPage
  }

  test('a form in a shared header reads and dispatches its own inputs', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    const sharedPage = addSharedHeaderForm(context.builder)
    context.element = sharedPage.elementMap[21]

    expect(dataProvider.getDataContent(context)).toEqual({
      22: 'Grace',
      23: 'Hopper',
    })
    expect(dataProvider.getDataChunk(context, ['22'])).toBe('Grace')
    expect(dataProvider.getActionDispatchContext(context)).toEqual([
      { 22: 'Grace', 23: 'Hopper' },
      {},
    ])
    expect(dataProvider.isValid(['22'], context)).toBe(true)
    expect(dataProvider.isValid(['3'], context)).toBe(false)
  })

  test('a form on a normal page reads no input of a shared header', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    addSharedHeaderForm(context.builder)

    expect(dataProvider.getDataContent(context)).toEqual({
      3: 'Ada',
      4: 'ada@example.com',
    })
    expect(dataProvider.getActionDispatchContext(context)).toEqual([
      { 3: 'Ada', 4: 'ada@example.com' },
      {},
    ])
    expect(dataProvider.isValid(['22'], context)).toBe(false)
  })

  test('a shared header form field reads no form data in its own formulas', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    const sharedPage = addSharedHeaderForm(context.builder)
    context.element = sharedPage.elementMap[23]
    context.dataScope = DATA_SCOPES.PRECEDING_FORM_DATA

    expect(dataProvider.getDataContent(context)).toEqual({})
    expect(dataProvider.isValid(['22'], context)).toBe(false)
  })

  test('dispatch preserves valid values inside hidden containers', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    const parent = {
      id: 5,
      page_id: context.page.id,
      type: 'column',
      visibility_condition: { formula: "get('form_data.4') = 'show'" },
      _: { elementNamespacePath: [] },
    }
    context.page.elementMap[5] = parent
    context.page.orderedElements.push(parent)
    context.page.graph = {
      0: 2,
      2: { children: { '': [5] } },
      5: { children: { 0: [3] }, next: { '': [4] } },
      3: {},
      4: {},
    }
    expect(provider.getDataContent(context)).toEqual({
      3: 'Ada',
      4: 'ada@example.com',
    })
    expect(provider.getActionDispatchContext(context)).toEqual([
      { 3: 'Ada', 4: 'ada@example.com' },
      {},
    ])
    context.page.formData[4].value = 'show'
    expect(provider.getActionDispatchContext(context)).toEqual([
      { 3: 'Ada', 4: 'show' },
      {},
    ])
  })

  test('dispatch preserves defaults on directly hidden inputs', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    context.page.elementMap[3].visibility_condition = { formula: 'false' }
    expect(provider.getActionDispatchContext(context)).toEqual([
      { 3: 'Ada', 4: 'ada@example.com' },
      {},
    ])
  })

  test('ancestor visibility and dispatched inputs use the selected nested repeat row', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    const repeat = {
      id: 5,
      page_id: 1,
      type: 'repeat',
      data_source_id: 1,
      _: { elementNamespacePath: [] },
    }
    const nestedRepeat = {
      id: 6,
      page_id: 1,
      type: 'repeat',
      data_source_id: null,
      schema_property: 'children',
      visibility_condition: {
        formula: "get('current_record.__idx__') = 0",
        mode: 'advanced',
      },
      _: { elementNamespacePath: [5] },
    }
    context.page.elementMap[6] = nestedRepeat
    context.page.orderedElements.unshift(nestedRepeat)
    context.page.graph[6] = { children: { '': [2] } }
    context.builder.pages.push({ id: 2, shared: true, dataSources: [] })
    context.page.dataSources = [
      {
        id: 1,
        type: 'csv_file_reader',
        schema: {
          type: 'array',
          items: {
            type: 'object',
            properties: {
              children: {
                type: 'array',
                items: { type: 'object', properties: {} },
              },
            },
          },
        },
      },
    ]
    context.page.elementMap[5] = repeat
    context.page.orderedElements.unshift(repeat)
    context.page.graph[0] = 5
    context.page.graph[5] = { children: { '': [6] } }
    for (const id of [2, 3, 4]) {
      context.page.elementMap[id]._.elementNamespacePath = [5, 6]
    }
    context.page.elementMap[2].visibility_condition = {
      formula: "get('current_record.__idx__') = 1",
      mode: 'advanced',
    }
    context.page.formData = {
      3: { 0: { 0: { value: 'First' }, 1: { value: 'Second' } } },
      4: {
        0: {
          0: { value: 'first@example.com' },
          1: { value: 'second@example.com' },
        },
      },
    }
    const formType = testApp.getRegistry().get('element', 'form_container')
    const isVisible = () =>
      formType.isVisible({
        element: context.element,
        applicationContext: context,
        checkAncestors: true,
      })
    context.recordIndexPath = [0, 0]
    expect(isVisible()).toBe(false)
    expect(provider.getActionDispatchContext(context)).toEqual([
      { 3: 'First', 4: 'first@example.com' },
      {},
    ])
    context.recordIndexPath = [0, 1]
    expect(isVisible()).toBe(true)
    expect(provider.getActionDispatchContext(context)).toEqual([
      { 3: 'Second', 4: 'second@example.com' },
      {},
    ])
    context.recordIndexPath = [1, 1]
    expect(isVisible()).toBe(false)
  })

  test('form data provider applies its requested data scope', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const applicationContext = formContainerPage()
    const excludingTargetSubtreeContext = {
      ...applicationContext,
      dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
    }

    expect(dataProvider.isValid(['3'])).toBe(true)
    expect(dataProvider.isValid(['3'], applicationContext)).toBe(true)
    expect(dataProvider.isValid(['3'], excludingTargetSubtreeContext)).toBe(
      false
    )
    expect(
      Object.keys(dataProvider.getDataSchema(applicationContext).properties)
    ).toEqual(['3', '4'])
    expect(
      dataProvider.getDataSchema(excludingTargetSubtreeContext).properties
    ).toEqual({})
  })

  test('form submit label editor offers inputs inside the form', async () => {
    const applicationContext = formContainerPage()
    const { page, element, builder } = applicationContext
    builder.theme = {}
    const wrapper = await mountSuspended(FormContainerElementForm, {
      props: { defaultValues: { ...element, styles: {} } },
      global: {
        provide: {
          ...applicationContext,
          currentPage: page,
          elementPage: page,
          mode: 'editing',
          formulaComponent: ApplicationBuilderFormulaInput,
          dataProvidersAllowed: ['form_data'],
          applicationContext: {
            ...applicationContext,
            dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
          },
        },
        stubs: { CustomStyleButton: true },
      },
    })
    const input = wrapper.findComponent(FormulaInputField)
    const formDataNode = input
      .props('nodesHierarchy')
      .flatMap((group) => group.nodes || [])
      .find((node) => node.identifier === 'form_data')
    expect(formDataNode.nodes.map((node) => node.identifier)).toEqual([
      '3',
      '4',
    ])
    wrapper.unmount()
  })

  test.each(['editing', 'public'])(
    'form submit label reads child inputs in %s mode',
    async (mode) => {
      const applicationContext = formContainerPage()
      const { page, element, builder } = applicationContext
      builder.theme = {}
      page.workflowActions = []
      element.styles = {}
      element.submit_button_label = { formula: "get('form_data.3')" }
      const wrapper = await mountSuspended(FormContainerElement, {
        props: { element },
        global: {
          provide: {
            ...applicationContext,
            currentPage: page,
            elementPage: page,
            mode,
            applicationContext: {
              ...applicationContext,
              mode,
              dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
            },
          },
          stubs: {
            ElementPreview: true,
            PageElement: true,
            ABButton: { template: '<button><slot /></button>' },
          },
        },
      })
      expect(wrapper.find('button').text()).toBe('Ada')
      await useNuxtApp().$store.dispatch('formData/setFormData', {
        page,
        uniqueElementId: '3',
        payload: { value: 'Grace', isValid: true, touched: true },
      })
      expect(wrapper.find('button').text()).toBe('Grace')
      wrapper.unmount()
    }
  )

  test.each([
    [3, '4', 'ada@example.com'],
    [4, '3', 'Ada'],
  ])('input %s can read its sibling input %s', (targetId, siblingId, value) => {
    const applicationContext = formContainerPage()
    applicationContext.element = applicationContext.page.elementMap[targetId]
    applicationContext.dataScope = DATA_SCOPES.EXCLUDE_TARGET_SUBTREE
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    expect(provider.getDataChunk(applicationContext, [siblingId])).toBe(value)
    expect(
      Object.keys(provider.getDataSchema(applicationContext).properties)
    ).toEqual([siblingId])
  })

  /** Build a text input at the root of the page, not yet placed in its graph. */
  const rootInput = (id, namespacePath = []) => ({
    id,
    type: 'input_text',
    page_id: 1,
    _: { elementNamespacePath: namespacePath },
    label: { formula: '' },
    default_value: { formula: '' },
    placeholder: { formula: '' },
  })

  const formDataSchemaKeys = (provider, applicationContext) =>
    Object.keys(provider.getDataSchema(applicationContext).properties)

  test('preceding form data scope reads only the inputs before the target', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    context.dataScope = DATA_SCOPES.PRECEDING_FORM_DATA

    context.element = context.page.elementMap[4]
    expect(provider.getDataChunk(context, ['3'])).toBe('Ada')
    expect(provider.getDataChunk(context, ['4'])).toBeNull()
    expect(formDataSchemaKeys(provider, context)).toEqual(['3'])
    expect(provider.isValid(['3'], context)).toBe(true)
    expect(provider.isValid(['4'], context)).toBe(false)

    context.element = context.page.elementMap[3]
    expect(provider.getDataSchema(context).properties).toEqual({})
    expect(provider.isValid(['4'], context)).toBe(false)
    expect(provider.getDataChunk(context, ['4'])).toBeNull()
  })

  test.each([
    ['after', ['3', '4']],
    ['before', []],
  ])(
    'a root input %s the form container reads its preceding inputs',
    (position, expectedKeys) => {
      const provider = testApp
        .getRegistry()
        .get('builderDataProvider', 'form_data')
      const context = formContainerPage()
      const { page } = context
      const input = rootInput(5)
      page.elementMap[5] = input
      if (position === 'after') {
        page.orderedElements.push(input)
        page.graph[2].next = { '': [5] }
        page.graph[5] = {}
      } else {
        page.orderedElements.unshift(input)
        page.graph[0] = 5
        page.graph[5] = { next: { '': [2] } }
      }
      context.element = input
      context.dataScope = DATA_SCOPES.PRECEDING_FORM_DATA

      expect(formDataSchemaKeys(provider, context)).toEqual(expectedKeys)
      expect(provider.getDataContent(context)).toEqual(
        position === 'after' ? { 3: 'Ada', 4: 'ada@example.com' } : {}
      )
    }
  )

  test('preceding form data scope keeps the repeat namespace rule', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    const { page } = context
    // Page order: input 7, repeat 5 (inputs 8 then 9), input 10, then the
    // form container 2 with its inputs 3 and 4.
    const repeat = {
      id: 5,
      page_id: 1,
      type: 'repeat',
      data_source_id: 1,
      _: { elementNamespacePath: [] },
    }
    const beforeRepeat = rootInput(7)
    const firstInRepeat = rootInput(8, [5])
    const secondInRepeat = rootInput(9, [5])
    const afterRepeat = rootInput(10)
    page.dataSources = [
      {
        id: 1,
        type: 'csv_file_reader',
        schema: {
          type: 'array',
          items: { type: 'object', properties: {} },
        },
      },
    ]
    for (const element of [
      repeat,
      beforeRepeat,
      firstInRepeat,
      secondInRepeat,
      afterRepeat,
    ]) {
      page.elementMap[element.id] = element
    }
    page.orderedElements.unshift(
      beforeRepeat,
      repeat,
      firstInRepeat,
      secondInRepeat,
      afterRepeat
    )
    page.graph[0] = 7
    page.graph[7] = { next: { '': [5] } }
    page.graph[5] = { children: { '': [8] }, next: { '': [10] } }
    page.graph[8] = { next: { '': [9] } }
    page.graph[9] = {}
    page.graph[10] = { next: { '': [2] } }
    context.dataScope = DATA_SCOPES.PRECEDING_FORM_DATA

    context.element = secondInRepeat
    expect(formDataSchemaKeys(provider, context)).toEqual(['7', '8'])
    expect(provider.isValid(['8'], context)).toBe(true)
    expect(provider.isValid(['7'], context)).toBe(true)
    expect(provider.isValid(['10'], context)).toBe(false)

    context.element = afterRepeat
    expect(formDataSchemaKeys(provider, context)).toEqual(['7'])
    expect(provider.isValid(['8'], context)).toBe(false)
    expect(provider.isValid(['9'], context)).toBe(false)
  })

  test('preceding form data scope reads nothing on a shared page or off the page', () => {
    const provider = testApp
      .getRegistry()
      .get('builderDataProvider', 'form_data')
    const context = formContainerPage()
    context.dataScope = DATA_SCOPES.PRECEDING_FORM_DATA
    context.element = context.page.elementMap[4]

    context.page.shared = true
    expect(provider.getDataSchema(context).properties).toEqual({})
    expect(provider.isValid(['3'], context)).toBe(false)

    context.page.shared = false
    context.element = rootInput(42)
    expect(provider.getDataSchema(context).properties).toEqual({})
  })

  test.each(['before form', 'after form', 'inside form'])(
    'a heading %s can select and render form inputs',
    async (position) => {
      const { page, builder, workspace } = formContainerPage()
      const heading = {
        id: 5,
        type: 'heading',
        page_id: page.id,
        level: 1,
        styles: {},
        value: { formula: "get('form_data.3')" },
      }
      page.graph[5] = {}
      if (position === 'before form') {
        page.graph[0] = 5
        page.graph[5] = { next: { '': [2] } }
      } else if (position === 'after form') {
        page.graph[2].next = { '': [5] }
      } else {
        page.graph[4].next = { '': [5] }
      }
      builder.theme = {}
      builder.pages = [page, { id: 2, shared: true, dataSources: [] }]
      page.dataSources = []
      const store = useNuxtApp().$store
      store.commit('element/SET_ITEMS', {
        builder,
        page,
        elements: [...page.orderedElements, heading],
      })
      for (const element of page.orderedElements) {
        await store.dispatch('element/_setElementNamespacePath', {
          page,
          element,
        })
      }
      builder.selectedElement = page.elementMap[5]
      const applicationContext = {
        page,
        builder,
        workspace,
        element: builder.selectedElement,
        mode: 'editing',
        dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
      }
      const provide = {
        builder,
        workspace,
        currentPage: page,
        elementPage: page,
        mode: 'editing',
        formulaComponent: ApplicationBuilderFormulaInput,
        applicationContext,
      }
      const editor = await mountSuspended(GeneralSidePanel, {
        global: { provide, stubs: { CustomStyleButton: true } },
      })
      const formDataNode = editor
        .findComponent(FormulaInputField)
        .props('nodesHierarchy')
        .flatMap((group) => group.nodes || [])
        .find((node) => node.identifier === 'form_data')
      expect(formDataNode.nodes.map((node) => node.identifier)).toEqual([
        '3',
        '4',
      ])
      const rendered = await mountSuspended(HeadingElement, {
        props: { element: builder.selectedElement },
        global: { provide },
      })
      expect(rendered.text()).toBe('Ada')
      await store.dispatch('formData/setFormData', {
        page,
        uniqueElementId: '3',
        payload: { value: 'Grace', isValid: true, touched: true },
      })
      expect(rendered.text()).toBe('Grace')
      editor.unmount()
      rendered.unmount()
    }
  )

  /**
   * Mounts the General side panel of `selectedId` on the form container page.
   * The `extraElements` must already be placed in `page.graph`.
   */
  const mountGeneralSidePanel = async (context, selectedId, extraElements) => {
    const { page, builder, workspace } = context
    builder.theme = {}
    builder.pages = [page, { id: 2, shared: true, dataSources: [] }]
    page.dataSources = []
    const store = useNuxtApp().$store
    store.commit('element/SET_ITEMS', {
      builder,
      page,
      elements: [...page.orderedElements, ...(extraElements || [])],
    })
    for (const element of page.orderedElements) {
      await store.dispatch('element/_setElementNamespacePath', {
        page,
        element,
      })
    }
    builder.selectedElement = page.elementMap[selectedId]
    const applicationContext = {
      page,
      builder,
      workspace,
      element: builder.selectedElement,
      mode: 'editing',
      dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
    }
    return await mountSuspended(GeneralSidePanel, {
      global: {
        provide: {
          builder,
          workspace,
          currentPage: page,
          elementPage: page,
          mode: 'editing',
          formulaComponent: ApplicationBuilderFormulaInput,
          applicationContext,
        },
        stubs: { CustomStyleButton: true },
      },
    })
  }

  /** The form data node offered by a formula input, if any. */
  const formDataNodeOf = (formulaInput) =>
    formulaInput
      .props('nodesHierarchy')
      .flatMap((group) => group.nodes || [])
      .find((node) => node.identifier === 'form_data')

  const formDataIdentifiersOf = (formulaInput) =>
    formDataNodeOf(formulaInput).nodes.map((node) => node.identifier)

  test('a form element general panel offers only the form elements before it', async () => {
    const context = formContainerPage()
    const editor = await mountGeneralSidePanel(context, 4)

    const formulaInputs = editor.findAllComponents(FormulaInputField)
    expect(formulaInputs.length).toBeGreaterThan(0)
    for (const formulaInput of formulaInputs) {
      expect(formDataIdentifiersOf(formulaInput)).toEqual(['3'])
    }
    editor.unmount()
  })

  test('the first form element general panel offers no form data', async () => {
    const context = formContainerPage()
    const editor = await mountGeneralSidePanel(context, 3)

    const formulaInputs = editor.findAllComponents(FormulaInputField)
    expect(formulaInputs.length).toBeGreaterThan(0)
    for (const formulaInput of formulaInputs) {
      expect(formDataNodeOf(formulaInput)).toBeUndefined()
    }
    editor.unmount()
  })

  test.each([
    [3, "get('form_data.4')", false],
    [3, "get('form_data.3')", false],
    [4, "get('form_data.3')", true],
  ])(
    'a form element %s general panel validates %s as %s',
    async (selectedId, formula, valid) => {
      const context = formContainerPage()
      const editor = await mountGeneralSidePanel(context, selectedId)

      const validationContext = editor
        .findComponent(FormulaInputField)
        .props('validationContext')
      expect(validationContext.applicationContext.dataScope).toBe(
        DATA_SCOPES.PRECEDING_FORM_DATA
      )
      const functions = new RuntimeFunctionCollection(testApp.getRegistry())
      expect(
        isFormulaValid(formula, functions, false, validationContext).valid
      ).toBe(valid)
      editor.unmount()
    }
  )

  test('a form element general panel follows a move of the selected element', async () => {
    const context = formContainerPage()
    const { page } = context
    page.elementMap[4].label = { formula: "get('form_data.3')" }
    const editor = await mountGeneralSidePanel(context, 4)
    const labelInput = editor.findComponent(FormulaInputField)
    expect(labelInput.vm.isFormulaInvalid).toBe(false)

    // Input 4 is moved above input 3, which its label reads, and stays
    // selected, so the panel is not mounted again.
    const store = useNuxtApp().$store
    await store.dispatch('element/forceMove', {
      page,
      elementId: 4,
      referenceElementId: 3,
      position: 'north',
    })
    await flushPromises()
    expect(page.orderedElements.map(({ id }) => id)).toEqual([2, 4, 3])
    expect(formDataNodeOf(labelInput)).toBeUndefined()
    expect(labelInput.vm.isFormulaInvalid).toBe(true)
    // Input 3 still exists, so the invalid reference keeps its name.
    const chip = editor.find('.get-formula-component')
    expect(chip.classes()).toContain('get-formula-component--error')
    expect(chip.find('.get-formula-component__leaf').text()).toBe('Name')

    await store.dispatch('element/forceMove', {
      page,
      elementId: 4,
      referenceElementId: 3,
      position: 'south',
    })
    await flushPromises()
    expect(formDataIdentifiersOf(labelInput)).toEqual(['3'])
    expect(labelInput.vm.isFormulaInvalid).toBe(false)
    editor.unmount()
  })

  // Input 3 is offered no form data and input 4 is offered input 3.
  test.each([3, 4])(
    'a form element %s general panel shows a deleted form element as missing',
    async (selectedId) => {
      const context = formContainerPage()
      // No element of the page has the id 96: it was deleted.
      context.page.elementMap[selectedId].label = {
        formula: "get('form_data.96')",
      }
      const editor = await mountGeneralSidePanel(context, selectedId)
      await flushPromises()

      const chip = editor.find('.get-formula-component')
      expect(chip.classes()).toContain('get-formula-component--error')
      expect(chip.find('.get-formula-component__source').text()).toBe(
        'dataProviderType.formData'
      )
      expect(chip.find('.get-formula-component__leaf').text()).toBe(
        'formDataProviderType.nodeMissing'
      )
      editor.unmount()
    }
  )

  // Input 3 can't read itself or input 4, which is placed after it.
  test.each([
    [4, 'Email'],
    [3, 'Name'],
  ])(
    'a form element general panel names the form element %s it cannot read',
    async (readId, name) => {
      const context = formContainerPage()
      context.page.elementMap[3].placeholder = {
        formula: `get('form_data.${readId}')`,
      }
      const editor = await mountGeneralSidePanel(context, 3)
      await flushPromises()

      const chip = editor.find('.get-formula-component')
      expect(chip.classes()).toContain('get-formula-component--error')
      expect(chip.find('.get-formula-component__source').text()).toBe(
        'dataProviderType.formData'
      )
      expect(chip.find('.get-formula-component__leaf').text()).toBe(name)
      editor.unmount()
    }
  )

  test('a form element general panel follows the deletion of the element it reads', async () => {
    const context = formContainerPage()
    const { page, builder } = context
    page.elementMap[4].label = { formula: "get('form_data.3')" }
    const editor = await mountGeneralSidePanel(context, 4)
    await flushPromises()
    const chip = editor.find('.get-formula-component')
    expect(chip.classes()).not.toContain('get-formula-component--error')
    expect(chip.find('.get-formula-component__leaf').text()).not.toBe(
      'formDataProviderType.nodeMissing'
    )

    const store = useNuxtApp().$store
    await store.dispatch('element/graphRemove', {
      page,
      element: page.elementMap[3],
    })
    await store.dispatch('element/forceDelete', { builder, page, elementId: 3 })
    await flushPromises()

    expect(chip.classes()).toContain('get-formula-component--error')
    expect(chip.find('.get-formula-component__leaf').text()).toBe(
      'formDataProviderType.nodeMissing'
    )
    editor.unmount()
  })

  test.each([
    ['after form', ['3', '4']],
    ['before form', null],
  ])(
    'a rating input %s offers only the form elements before it',
    async (position, expectedIdentifiers) => {
      const context = formContainerPage()
      const { page } = context
      const rating = {
        id: 5,
        type: 'rating_input',
        page_id: page.id,
        label: { formula: '' },
        value: { formula: '' },
        required: false,
        max_value: 5,
        color: 'primary',
        rating_style: 'star',
        styles: {},
      }
      if (position === 'before form') {
        page.graph[0] = 5
        page.graph[5] = { next: { '': [2] } }
      } else {
        page.graph[2].next = { '': [5] }
        page.graph[5] = {}
      }
      const editor = await mountGeneralSidePanel(context, 5, [rating])

      const formulaInputs = editor.findAllComponents(FormulaInputField)
      // The label and the value formulas.
      expect(formulaInputs).toHaveLength(2)
      for (const formulaInput of formulaInputs) {
        if (expectedIdentifiers) {
          expect(formDataIdentifiersOf(formulaInput)).toEqual(
            expectedIdentifiers
          )
        } else {
          expect(formDataNodeOf(formulaInput)).toBeUndefined()
        }
      }
      editor.unmount()
    }
  )

  test('a form element general panel offers no form data on a shared page', async () => {
    const context = formContainerPage()
    context.page.shared = true
    const editor = await mountGeneralSidePanel(context, 4)

    const formulaInputs = editor.findAllComponents(FormulaInputField)
    expect(formulaInputs.length).toBeGreaterThan(0)
    for (const formulaInput of formulaInputs) {
      expect(formDataNodeOf(formulaInput)).toBeUndefined()
    }
    editor.unmount()
  })

  test('current record dispatch preserves nested row indexes', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'current_record')

    expect(
      dataProvider.getActionDispatchContext({
        recordId: 42,
        recordIndexPath: [0, 1],
      })
    ).toEqual({ record_id: 42, index_path: [0, 1] })
  })

  test('current record provider applies target element data scopes', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'current_record')
    const table = {
      id: 2,
      type: 'table',
      page_id: 1,
      data_source_id: 1,
      schema_property: 'rows',
    }
    const page = {
      id: 1,
      dataSources: [
        {
          id: 1,
          type: 'csv_file_reader',
          schema: {
            type: 'array',
            items: {
              properties: {
                rows: {
                  type: 'array',
                  items: { properties: { name: { type: 'string' } } },
                },
              },
            },
          },
        },
      ],
      elementMap: { 2: table },
      orderedElements: [table],
      graph: { 0: 2, 2: {} },
    }
    const applicationContext = {
      builder: { id: 1, pages: [page, { id: 2, shared: true }] },
      page,
      element: table,
    }

    expect(dataProvider.getDataSchema(applicationContext)).toBeNull()
    expect(
      dataProvider.getDataSchema({
        ...applicationContext,
        dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
      }).properties
    ).toHaveProperty('name')
    expect(
      dataProvider.getDataSchema({
        ...applicationContext,
        dataScope: DATA_SCOPES.INCLUDE_TARGET_DATA_SOURCE,
      }).properties
    ).toHaveProperty('rows')
  })

  test('table fields inside a repeat read their row while visibility reads the parent row', () => {
    const currentRecord = testApp
      .getRegistry()
      .get('builderDataProvider', 'current_record')
    const repeat = {
      id: 10,
      type: 'repeat',
      page_id: 1,
      data_source_id: 1,
      schema_property: null,
      _: {
        content: [
          { parentName: 'First', rows: [{ cellName: 'First cell' }] },
          { parentName: 'Second', rows: [{ cellName: 'Second cell' }] },
        ],
      },
    }
    const table = {
      id: 11,
      type: 'table',
      page_id: 1,
      data_source_id: null,
      schema_property: 'rows',
    }
    const heading = { id: 12, type: 'heading', page_id: 1 }
    const page = {
      id: 1,
      dataSources: [
        {
          id: 1,
          type: 'csv_file_reader',
          schema: {
            type: 'array',
            items: {
              type: 'object',
              properties: {
                parentName: { type: 'string' },
                rows: {
                  type: 'array',
                  items: {
                    type: 'object',
                    properties: { cellName: { type: 'string' } },
                  },
                },
              },
            },
          },
        },
      ],
      elementMap: { 10: repeat, 11: table, 12: heading },
      graph: {
        0: 10,
        10: { children: { '': [11] } },
        11: { next: { '': [12] } },
        12: {},
      },
    }
    const builder = { id: 1, pages: [page, { id: 2, shared: true }] }
    const parentContext = {
      builder,
      page,
      element: repeat,
      recordIndexPath: [1],
      dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
    }
    const tableContext = { ...parentContext, element: table }

    // A normal element inside the repeat reads the selected repeat record.
    expect(
      currentRecord.getDataChunk({ ...parentContext, element: heading }, [
        'parentName',
      ])
    ).toBe('Second')
    // The table's collection field reads its own selected row.
    expect(
      TableElement.methods.resolveRowFormula.call(
        {
          $registry: testApp.getRegistry(),
          applicationContext: tableContext,
          resolveFormula: (_formula, formulaContext) =>
            formulaContext['current_record.cellName'],
        },
        'get(current_record.cellName)',
        0
      )
    ).toBe('Second cell')
    expect(currentRecord.getDataSchema(tableContext).properties).toHaveProperty(
      'cellName'
    )

    // The table's visibility formula uses its parent repeat record instead.
    const visibilityContext = {
      ...tableContext,
      dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
    }
    expect(currentRecord.getDataChunk(visibilityContext, ['parentName'])).toBe(
      'Second'
    )
    expect(
      currentRecord.getDataChunk(visibilityContext, ['cellName'])
    ).toBeNull()
    expect(
      currentRecord.getDataSchema(visibilityContext).properties
    ).not.toHaveProperty('cellName')

    // The nested collection's schema picker sees the parent row's `rows`
    // property, not the table row properties defined by that property.
    const dataSourceContext = {
      ...tableContext,
      dataScope: DATA_SCOPES.INCLUDE_TARGET_DATA_SOURCE,
    }
    expect(
      currentRecord.getDataSchema(dataSourceContext).properties
    ).toHaveProperty('rows')
    expect(
      currentRecord.getDataSchema(dataSourceContext).properties
    ).not.toHaveProperty('cellName')
  })

  test('record selector inside a repeat uses its own options but its parent for visibility', () => {
    const currentRecord = testApp
      .getRegistry()
      .get('builderDataProvider', 'current_record')
    const repeat = {
      id: 10,
      type: 'repeat',
      page_id: 1,
      data_source_id: 1,
      schema_property: null,
      _: {
        content: [{ parentName: 'First' }, { parentName: 'Second' }],
      },
    }
    const recordSelector = {
      id: 20,
      type: 'record_selector',
      page_id: 1,
      data_source_id: 2,
      schema_property: null,
      _: {
        content: [
          { id: 201, choiceName: 'First choice' },
          { id: 202, choiceName: 'Second choice' },
        ],
      },
    }
    const page = {
      id: 1,
      dataSources: [
        {
          id: 1,
          type: 'csv_file_reader',
          schema: {
            type: 'array',
            items: {
              type: 'object',
              properties: { parentName: { type: 'string' } },
            },
          },
        },
        {
          id: 2,
          type: 'csv_file_reader',
          schema: {
            type: 'array',
            items: {
              type: 'object',
              properties: { choiceName: { type: 'string' } },
            },
          },
        },
      ],
      elementMap: { 10: repeat, 20: recordSelector },
      graph: { 0: 10, 10: { children: { '': [20] } }, 20: {} },
    }
    const applicationContext = {
      builder: { id: 1, pages: [page, { id: 2, shared: true }] },
      page,
      element: recordSelector,
      recordIndexPath: [1],
      dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
    }

    const options = RecordSelectorElement.computed.resolvedOptions.call({
      $registry: testApp.getRegistry(),
      applicationContext,
      element: { option_name_suffix: { formula: '' } },
      elementContent: recordSelector._.content,
      getId: (record) => record.id,
      resolveFormula(_formula, formulaContext) {
        return resolveFormulaMixin.methods.getRuntimeFormulaContext.call(
          this,
          formulaContext(this.applicationContext)
        )['current_record.choiceName']
      },
      dataSourceType: { getRecordName: () => 'Option' },
      dataSource: page.dataSources[0],
      defaultValueOptions: [],
      fallbackOptions: [],
      $t: (key) => key,
    })
    expect(options.map(({ nameSuffix }) => nameSuffix)).toEqual([
      'First choice',
      'Second choice',
    ])
    expect(
      currentRecord.getDataSchema(applicationContext).properties
    ).toHaveProperty('choiceName')
    expect(
      currentRecord.getDataSchema({
        ...applicationContext,
        dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
      }).properties
    ).toHaveProperty('parentName')
    expect(
      currentRecord.getDataChunk(
        {
          ...applicationContext,
          dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
        },
        ['parentName']
      )
    ).toBe('Second')
    expect(
      currentRecord.getDataChunk(
        {
          ...applicationContext,
          dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
        },
        ['choiceName']
      )
    ).toBeNull()
  })

  test('data source context provider skips data sources without context data', () => {
    const dataProvider = testApp
      .getRegistry()
      .get('builderDataProvider', 'data_source_context')

    const contextDataSchema = {
      type: 'object',
      properties: { 1: { type: 'object', title: 'Status' } },
    }
    const page = {
      id: 1,
      dataSources: [
        {
          id: 10,
          type: 'local_baserow_get_row',
          context_data_schema: contextDataSchema,
        },
        { id: 11, type: 'http_get', url: { formula: "'https://x'" } },
        {
          id: 12,
          type: 'http_get',
          url: { formula: "'https://x'" },
          returns_list: true,
        },
      ],
    }
    const sharedPage = { id: 2, shared: true, dataSources: [] }
    const applicationContext = {
      builder: { pages: [sharedPage, page] },
      page,
    }

    expect(dataProvider.getDataSchema(applicationContext)).toEqual({
      type: 'object',
      properties: { 10: { ...contextDataSchema, order: 0 } },
    })
  })
})
