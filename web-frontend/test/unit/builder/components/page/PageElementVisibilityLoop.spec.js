import { defineComponent, h, reactive } from 'vue'
import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import PageElement from '@baserow/modules/builder/components/page/PageElement.vue'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

/**
 * Outside editing mode a hidden element unmounts, and a form element deletes
 * its form data when it unmounts. When visibility conditions read each
 * other's form data, showing or hiding one element can flip another one, and
 * so on forever. `PageElement` stops such a loop by keeping an element mounted
 * (but hidden) once its visibility flips a third time within one update.
 */
describe('PageElement visibility loops', () => {
  let testApp
  let errors

  beforeEach(() => {
    testApp = new TestApp()
    errors = []
    const record = (...args) => errors.push(args.map(String).join(' '))
    vi.spyOn(console, 'error').mockImplementation(record)
    vi.spyOn(console, 'warn').mockImplementation(record)
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  const baseInput = (overrides) => ({
    type: 'input_text',
    page_id: 1,
    css_classes: '',
    styles: {},
    style_background_file: null,
    visibility: 'all',
    roles: [],
    role_type: 'allow_all',
    label: { mode: 'raw', formula: '' },
    placeholder: { mode: 'raw', formula: '' },
    default_value: { mode: 'raw', formula: '' },
    visibility_condition: { formula: '' },
    required: false,
    validation_type: 'any',
    is_multiline: false,
    rows: 3,
    input_type: 'text',
    ...overrides,
  })

  const input = (id, defaultValue, condition = '', overrides = {}) =>
    baseInput({
      id,
      default_value: { mode: 'raw', formula: defaultValue },
      visibility_condition: { formula: condition },
      ...overrides,
    })

  // A (11): default "q", visible while B is empty.
  // B (12): default "x", visible while A equals "q".
  const pairAB = () => [
    input(11, 'q', "is_empty(get('form_data.12'))"),
    input(12, 'x', "get('form_data.11') = 'q'"),
  ]

  /**
   * Mounts the root elements of a page through the real `PageElement`.
   *
   * @param {Array} elements - The element definitions of the page.
   * @param {String} mode - The page mode.
   * @param {Object} graph - The page graph, built from the elements when omitted.
   * @param {Object} formData - Form values by element id, as a server render
   *   leaves them in the store.
   * @param {Array} dataSources - The data sources of the page.
   * @param {Object} content - Rows by collection element id, as if they were
   *   already fetched.
   */
  const mountPage = async ({
    elements,
    mode = 'public',
    graph = {},
    formData = null,
    dataSources = [],
    content = {},
  }) => {
    const page = reactive({
      id: 1,
      path: '/',
      path_params: [],
      query_params: [],
      shared: false,
      dataSources,
      elements: [],
      workflowActions: [],
      graph,
    })
    const sharedPage = { id: 2, shared: true, elements: [], dataSources: [] }
    const builder = { id: 1, theme: {}, pages: [page, sharedPage] }
    for (const element of elements) {
      await testApp.store.dispatch('element/forceCreate', {
        page,
        element: reactive(element),
      })
    }
    for (const [id, rows] of Object.entries(content)) {
      page.elements.find((element) => element.id === Number(id))._.content =
        rows
    }
    if (formData) {
      for (const [id, value] of Object.entries(formData)) {
        await testApp.store.dispatch('formData/setFormData', {
          page,
          uniqueElementId: String(id),
          payload: {
            value,
            elementId: Number(id),
            touched: false,
            type: 'string',
            isValid: true,
          },
        })
      }
    }
    const rootElements = testApp.store.getters['element/getRootElements'](page)

    const Page = defineComponent({
      render: () =>
        rootElements.map((element) =>
          h(PageElement, { element, key: element.id })
        ),
    })
    const wrapper = await testApp.mount(Page, {
      global: {
        // Shows the translation parameters, so the toast tests can check them.
        mocks: {
          $t: (key, params) =>
            params ? `${key} ${JSON.stringify(params)}` : key,
        },
        provide: {
          workspace: {},
          dndContext: reactive({ draggedElement: null }),
          pageTopData: {},
          builder,
          currentPage: page,
          elementPage: page,
          mode,
          applicationContext: {
            builder,
            page,
            mode,
            dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
            recordIndexPath: [],
          },
        },
      },
    })
    await flushPromises()
    return { wrapper, page }
  }

  const recursiveErrors = () =>
    errors.filter((message) =>
      message.includes('Maximum recursive updates exceeded')
    )

  const inputValues = (wrapper) =>
    wrapper.findAll('input').map((i) => i.element.value)

  const elementWrappers = (wrapper) => wrapper.findAll('.element__wrapper')

  const isHidden = (domElement) => domElement.style.display === 'none'

  const hiddenWrappers = (wrapper) =>
    elementWrappers(wrapper).filter((w) => isHidden(w.element))

  // The `.element__wrapper` of the element with the given id.
  const wrapperOf = (wrapper, id) => {
    const pageElement = wrapper
      .findAllComponents(PageElement)
      .find((component) => component.props('element').id === id)
    expect(pageElement.element.classList.contains('element__wrapper')).toBe(
      true
    )
    return pageElement.element
  }

  const typeInto = async (wrapper, index, value) => {
    await wrapper.findAll('input')[index].setValue(value)
    await flushPromises()
  }

  const toasts = () => testApp.store.getters['builderToast/all']

  test('a client-side first render settles without looping', async () => {
    const { wrapper, page } = await mountPage({ elements: pairAB() })

    expect(recursiveErrors()).toEqual([])
    expect(elementWrappers(wrapper)).toHaveLength(2)
    const wrapperA = wrapperOf(wrapper, 11)
    const wrapperB = wrapperOf(wrapper, 12)
    expect(isHidden(wrapperA)).toBe(true)
    expect(wrapperA.querySelector('input').value).toBe('q')
    expect(isHidden(wrapperB)).toBe(false)
    expect(wrapperB.querySelector('input').value).toBe('x')
    expect(page.formData['11'].value).toBe('q')
    expect(page.formData['12'].value).toBe('x')
  })

  test('clearing B then typing into it settles without looping', async () => {
    const { wrapper } = await mountPage({
      elements: pairAB(),
      formData: { 11: 'q', 12: 'x' },
    })
    // Settled state after the server render: only B is shown, holding "x".
    expect(recursiveErrors()).toEqual([])
    expect(inputValues(wrapper)).toEqual(['x'])

    // Clearing B shows A again ("q") and keeps B shown, now empty.
    await typeInto(wrapper, 0, '')
    expect(recursiveErrors()).toEqual([])
    expect(inputValues(wrapper)).toEqual(['q', ''])

    // Typing a letter into B hides A, which used to delete A's form data,
    // which hid B, which deleted B's form data, which showed A again, ...
    await typeInto(wrapper, 1, 'a')
    expect(recursiveErrors()).toEqual([])
    expect(isHidden(wrapperOf(wrapper, 11))).toBe(true)
    // B's default was re-applied while the loop was cut.
    expect(wrapperOf(wrapper, 12).querySelector('input').value).toBe('x')

    // What is typed afterwards is kept.
    await typeInto(wrapper, 1, 'ab')
    expect(wrapperOf(wrapper, 12).querySelector('input').value).toBe('ab')
    expect(isHidden(wrapperOf(wrapper, 11))).toBe(true)

    // Clearing B shows A again.
    await typeInto(wrapper, 1, '')
    expect(isHidden(wrapperOf(wrapper, 11))).toBe(false)
    expect(inputValues(wrapper)).toEqual(['q', ''])
    expect(recursiveErrors()).toEqual([])
  })

  test('a default reading an earlier input settles without looping', async () => {
    const { wrapper } = await mountPage({
      elements: [
        input(11, 'q', "is_empty(get('form_data.12'))"),
        input(12, '', '', {
          default_value: { mode: 'advanced', formula: "get('form_data.11')" },
        }),
      ],
    })

    expect(recursiveErrors()).toEqual([])
    const wrapperA = wrapperOf(wrapper, 11)
    const wrapperB = wrapperOf(wrapper, 12)
    expect(isHidden(wrapperA)).toBe(true)
    expect(wrapperA.querySelector('input').value).toBe('q')
    expect(isHidden(wrapperB)).toBe(false)
    expect(wrapperB.querySelector('input').value).toBe('q')
  })

  test('three inputs in a ring settle without looping', async () => {
    const { wrapper } = await mountPage({
      elements: [
        input(31, 'q', "is_empty(get('form_data.33'))"),
        input(32, 'x', "get('form_data.31') = 'q'"),
        input(33, 'y', "get('form_data.32') = 'x'"),
      ],
    })

    expect(recursiveErrors()).toEqual([])
    expect(isHidden(wrapperOf(wrapper, 31))).toBe(true)
    expect(wrapperOf(wrapper, 31).querySelector('input').value).toBe('q')
    expect(isHidden(wrapperOf(wrapper, 32))).toBe(false)
    expect(isHidden(wrapperOf(wrapper, 33))).toBe(false)
  })

  test('a parent container whose condition reads a later input settles', async () => {
    const { wrapper, page } = await mountPage({
      elements: [
        baseInput({
          id: 41,
          type: 'simple_container',
          visibility_condition: { formula: "is_empty(get('form_data.43'))" },
        }),
        input(42, 'q', '', { parent_element_id: 41 }),
        input(43, 'x', "get('form_data.42') = 'q'"),
      ],
      graph: {
        0: 41,
        41: { children: { '': [42] }, next: { '': [43] } },
        42: {},
        43: {},
      },
    })

    expect(recursiveErrors()).toEqual([])
    expect(isHidden(wrapperOf(wrapper, 41))).toBe(true)
    expect(page.formData['42'].value).toBe('q')
    expect(page.formData['43'].value).toBe('x')
  })

  test('a cascade still hides and clears its dependent inputs', async () => {
    const { wrapper, page } = await mountPage({
      elements: [
        input(21, ''),
        input(22, 'yes', "get('form_data.21') = 'a'"),
        input(23, 'z', "get('form_data.22') = 'yes'"),
      ],
    })

    await typeInto(wrapper, 0, 'a')
    expect(inputValues(wrapper)).toEqual(['a', 'yes', 'z'])

    await typeInto(wrapper, 0, 'b')
    expect(elementWrappers(wrapper)).toHaveLength(1)
    expect(inputValues(wrapper)).toEqual(['b'])
    expect(Object.keys(page.formData)).toEqual(['21'])
    expect(recursiveErrors()).toEqual([])
  })

  test('a pair that reads each other and settles is left alone', async () => {
    const { wrapper, page } = await mountPage({
      elements: [
        input(61, '', "is_empty(get('form_data.62'))"),
        input(62, '', "is_empty(get('form_data.61'))"),
      ],
    })
    expect(inputValues(wrapper)).toHaveLength(2)
    expect(hiddenWrappers(wrapper)).toHaveLength(0)

    await typeInto(wrapper, 0, 'x')
    expect(elementWrappers(wrapper)).toHaveLength(1)
    expect(Object.keys(page.formData)).toEqual(['61'])

    await typeInto(wrapper, 0, '')
    expect(inputValues(wrapper)).toHaveLength(2)
    expect(hiddenWrappers(wrapper)).toHaveLength(0)
    expect(recursiveErrors()).toEqual([])
  })

  test('an element that flips twice in one update is left alone', async () => {
    // 72 is shown by the first part of its condition when 71 becomes "a", then
    // hidden again when 73 is shown and sets its default.
    const { wrapper, page } = await mountPage({
      elements: [
        input(71, ''),
        input(
          72,
          'h',
          "get('form_data.71') = 'a' && is_empty(get('form_data.73'))"
        ),
        input(73, 'yes', "get('form_data.71') = 'a'"),
      ],
    })

    await typeInto(wrapper, 0, 'a')
    expect(elementWrappers(wrapper)).toHaveLength(2)
    expect(inputValues(wrapper)).toEqual(['a', 'yes'])
    expect(hiddenWrappers(wrapper)).toHaveLength(0)
    expect(Object.keys(page.formData).sort()).toEqual(['71', '73'])

    await typeInto(wrapper, 0, 'b')
    expect(elementWrappers(wrapper)).toHaveLength(1)
    expect(Object.keys(page.formData)).toEqual(['71'])
    expect(recursiveErrors()).toEqual([])
  })

  test('flips in separate updates do not trip the guard', async () => {
    const { wrapper, page } = await mountPage({
      elements: [input(51, ''), input(52, 'yes', "get('form_data.51') = 'a'")],
    })

    for (let i = 0; i < 10; i++) {
      await typeInto(wrapper, 0, 'a')
      await typeInto(wrapper, 0, 'b')
    }

    expect(elementWrappers(wrapper)).toHaveLength(1)
    expect(Object.keys(page.formData)).toEqual(['51'])
    expect(recursiveErrors()).toEqual([])
  })

  test('in editing mode every element is still shown', async () => {
    const { wrapper } = await mountPage({
      elements: pairAB(),
      mode: 'editing',
    })

    expect(recursiveErrors()).toEqual([])
    expect(inputValues(wrapper)).toEqual(['q', 'x'])
    expect(hiddenWrappers(wrapper)).toHaveLength(0)
  })

  test('in editing mode the visibility conditions are not resolved', async () => {
    // Every element is shown in the editor, so the guard has nothing to watch.
    const isVisible = vi.spyOn(
      testApp.getRegistry().get('element', 'input_text'),
      'isVisible'
    )
    const { wrapper } = await mountPage({
      elements: pairAB(),
      mode: 'editing',
    })

    await typeInto(wrapper, 1, '')
    expect(isVisible).not.toHaveBeenCalled()
  })

  test('a kept element stays hidden when its repeat is collapsed and expanded', async () => {
    // In the editor only the first row of a repeat is editable: the other rows
    // are rendered in public mode, and the repeat hides them when collapsed.
    const { wrapper, page } = await mountPage({
      elements: [
        baseInput({
          id: 80,
          type: 'repeat',
          data_source_id: 1,
          schema_property: null,
          items_per_page: 20,
          items_per_row: { desktop: 1, tablet: 1, smartphone: 1 },
          vertical_gap: 0,
          horizontal_gap: 0,
          orientation: 'vertical',
          button_load_more_label: { formula: '' },
        }),
        ...pairAB().map((element) => ({ ...element, parent_element_id: 80 })),
      ],
      mode: 'editing',
      dataSources: [{ id: 1, type: 'local_baserow_list_rows', table_id: 1 }],
      content: { 80: [{ id: 1 }, { id: 2 }] },
      graph: {
        0: 80,
        80: { children: { '': [11] } },
        11: { next: { '': [12] } },
        12: {},
      },
    })
    const repeat = page.elements.find((element) => element.id === 80)
    // The `.element__wrapper` of the given element in the second row.
    const secondRow = (id) =>
      wrapper
        .findAllComponents(PageElement)
        .find(
          (component) =>
            component.props('element').id === id &&
            component.props('forceMode') === 'public'
        ).element
    const collapse = async (collapsed) => {
      repeat._.collapsed = collapsed
      await flushPromises()
    }

    // The loop of the second row was stopped: A is kept hidden, B is shown.
    expect(recursiveErrors()).toEqual([])
    expect(isHidden(secondRow(11))).toBe(true)
    expect(isHidden(secondRow(12))).toBe(false)

    await collapse(true)
    expect(isHidden(secondRow(11))).toBe(true)
    expect(isHidden(secondRow(12))).toBe(true)

    // A's condition is still false, so expanding the repeat must not show it.
    await collapse(false)
    expect(isHidden(secondRow(11))).toBe(true)
    expect(isHidden(secondRow(12))).toBe(false)
    expect(recursiveErrors()).toEqual([])
  })

  describe('the Preview warning', () => {
    test('names the input whose loop was stopped', async () => {
      const [a, b] = pairAB()
      a.label = { mode: 'raw', formula: 'Reason' }
      await mountPage({ elements: [a, b], mode: 'preview' })

      expect(recursiveErrors()).toEqual([])
      expect(toasts()).toHaveLength(1)
      expect(toasts()[0]).toMatchObject({
        type: 'warning',
        title: 'builderToast.visibilityLoopTitle',
        message: 'builderToast.visibilityLoopMessage {"name":"Reason"}',
      })
    })

    test('names the element type when there is no label', async () => {
      await mountPage({
        elements: [
          baseInput({
            id: 41,
            type: 'simple_container',
            visibility_condition: { formula: "is_empty(get('form_data.43'))" },
          }),
          input(42, 'q', '', { parent_element_id: 41 }),
          input(43, 'x', "get('form_data.42') = 'q'"),
        ],
        mode: 'preview',
        graph: {
          0: 41,
          41: { children: { '': [42] }, next: { '': [43] } },
          42: {},
          43: {},
        },
      })

      expect(recursiveErrors()).toEqual([])
      expect(toasts()).toHaveLength(1)
      expect(toasts()[0].message).toBe(
        'builderToast.visibilityLoopMessage {"name":"elementType.simpleContainer"}'
      )
    })

    test('is not shown on the published page', async () => {
      await mountPage({ elements: pairAB(), mode: 'public' })

      expect(recursiveErrors()).toEqual([])
      expect(toasts()).toEqual([])
    })

    test('is not shown for a cascade', async () => {
      const { wrapper } = await mountPage({
        elements: [
          input(21, ''),
          input(22, 'yes', "get('form_data.21') = 'a'"),
          input(23, 'z', "get('form_data.22') = 'yes'"),
        ],
        mode: 'preview',
      })

      await typeInto(wrapper, 0, 'a')
      await typeInto(wrapper, 0, 'b')
      expect(toasts()).toEqual([])
    })

    test('is not shown for a pair that reads each other and settles', async () => {
      const { wrapper } = await mountPage({
        elements: [
          input(61, '', "is_empty(get('form_data.62'))"),
          input(62, '', "is_empty(get('form_data.61'))"),
        ],
        mode: 'preview',
      })

      await typeInto(wrapper, 0, 'x')
      await typeInto(wrapper, 0, '')
      expect(toasts()).toEqual([])
    })

    test('is not shown for an element that flips twice in one update', async () => {
      const { wrapper } = await mountPage({
        elements: [
          input(71, ''),
          input(
            72,
            'h',
            "get('form_data.71') = 'a' && is_empty(get('form_data.73'))"
          ),
          input(73, 'yes', "get('form_data.71') = 'a'"),
        ],
        mode: 'preview',
      })

      await typeInto(wrapper, 0, 'a')
      await typeInto(wrapper, 0, 'b')
      expect(toasts()).toEqual([])
    })
  })
})
