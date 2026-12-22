import { mountSuspended } from '@nuxt/test-utils/runtime'
import { Suspense, defineComponent, h, nextTick, reactive, ref } from 'vue'
import flushPromises from 'flush-promises'

describe('form elements reading preceding form data', () => {
  let store
  const wrappers = []

  beforeEach(() => {
    store = useNuxtApp().$store
  })

  afterEach(() => {
    wrappers.splice(0).forEach((wrapper) => wrapper.unmount())
  })

  const textInput = (id, overrides = {}) => ({
    id,
    type: 'input_text',
    validation_type: 'any',
    default_value: { formula: '' },
    label: { formula: '' },
    placeholder: { formula: '' },
    required: false,
    input_type: 'text',
    is_multiline: false,
    rows: 1,
    styles: {},
    ...overrides,
  })

  const ratingInput = (id, overrides = {}) => ({
    id,
    type: 'rating_input',
    label: { formula: '' },
    value: { formula: '' },
    required: false,
    max_value: 5,
    color: 'primary',
    rating_style: 'star',
    styles: {},
    ...overrides,
  })

  /** A choice whose options are the comma-separated values of input 1. */
  const choiceOfInput1 = (id, overrides = {}) => ({
    id,
    type: 'choice',
    label: { formula: '' },
    default_value: { formula: '' },
    placeholder: { formula: '' },
    required: false,
    multiple: false,
    show_as_dropdown: false,
    option_type: 'formulas',
    options: [],
    formula_value: { formula: "get('form_data.1')" },
    formula_name: { formula: "get('form_data.1')" },
    styles: {},
    ...overrides,
  })

  /**
   * Creates the given elements at the root of one page, in this order, and
   * mounts a component for each with its own application context and no data
   * scope, so that the form element mixin supplies it. `wrap` returns the
   * component to mount for an element's component.
   */
  const mountElements = async (
    elements,
    mode = 'public',
    wrap = (component) => component
  ) => {
    const graph = { 0: elements[0].id }
    elements.forEach(({ id }, index) => {
      graph[id] =
        index < elements.length - 1
          ? { next: { '': [elements[index + 1].id] } }
          : {}
    })
    const page = reactive({
      id: 1,
      elements: [],
      workflowActions: [],
      dataSources: [],
      graph,
    })
    const sharedPage = {
      id: 2,
      shared: true,
      elements: [],
      workflowActions: [],
      dataSources: [],
    }
    const builder = {
      id: 1,
      theme: { primary_color: '#ccc' },
      pages: [sharedPage, page],
    }
    const reactiveElements = elements.map((element) =>
      reactive({ page_id: page.id, ...element })
    )
    for (const element of reactiveElements) {
      await store.dispatch('element/forceCreate', { page, element })
    }
    const mounted = []
    for (const element of reactiveElements) {
      const wrapper = await mountSuspended(
        wrap(store.$registry.get('element', element.type).component),
        {
          props: { element },
          global: {
            provide: {
              builder,
              currentPage: page,
              elementPage: page,
              mode,
              applicationContext: { builder, page, mode, element },
              element,
              workspace: {},
            },
          },
        }
      )
      wrappers.push(wrapper)
      mounted.push(wrapper)
    }
    return { wrappers: mounted, page }
  }

  const formDataValue = (page, id) =>
    store.getters['formData/getElementFormEntry'](page, `${id}`)?.value

  test('a default value and a label read an earlier input and follow it', async () => {
    const {
      wrappers: [a, b],
    } = await mountElements([
      textInput(1),
      textInput(2, {
        default_value: { formula: "get('form_data.1')" },
        label: { formula: "concat('For ', get('form_data.1'))" },
      }),
    ])

    await a.get('input').setValue('Ada')
    await nextTick()
    expect(b.get('input').element.value).toBe('Ada')
    expect(b.text()).toContain('For Ada')

    await a.get('input').setValue('Grace')
    await nextTick()
    expect(b.get('input').element.value).toBe('Grace')
    expect(b.text()).toContain('For Grace')
  })

  test('a default value is not followed anymore once the visitor edited the field', async () => {
    const {
      wrappers: [a, b],
      page,
    } = await mountElements([
      textInput(1),
      textInput(2, { default_value: { formula: "get('form_data.1')" } }),
    ])

    await a.get('input').setValue('Adx')
    await nextTick()
    expect(b.get('input').element.value).toBe('Adx')

    await b.get('input').setValue('Adx - welcome back!')
    await nextTick()

    await a.get('input').setValue('Ada')
    await nextTick()
    expect(b.get('input').element.value).toBe('Adx - welcome back!')
    expect(formDataValue(page, 2)).toBe('Adx - welcome back!')
  })

  test('a default value is still followed in the editor after typing in the field', async () => {
    const {
      wrappers: [a, b],
    } = await mountElements(
      [
        textInput(1),
        textInput(2, { default_value: { formula: "get('form_data.1')" } }),
      ],
      'editing'
    )

    await b.get('input').setValue('typed in the editor')
    await nextTick()

    await a.get('input').setValue('Ada')
    await nextTick()
    expect(b.get('input').element.value).toBe('Ada')
  })

  test('a default value does not read a later input', async () => {
    const {
      wrappers: [a, b],
      page,
    } = await mountElements([
      textInput(1, { default_value: { formula: "get('form_data.2')" } }),
      textInput(2),
    ])

    await b.get('input').setValue('Ada')
    await nextTick()
    expect(formDataValue(page, 2)).toBe('Ada')
    expect(a.get('input').element.value).toBe('')
    expect(formDataValue(page, 1)).toBe('')
  })

  test('a default value and a label do not read their own input', async () => {
    const {
      wrappers: [a],
      page,
    } = await mountElements([
      textInput(1, {
        default_value: { formula: "upper(get('form_data.1'))" },
        label: { formula: "concat('For ', get('form_data.1'))" },
      }),
    ])

    expect(a.get('input').element.value).toBe('')
    expect(formDataValue(page, 1)).toBe('')

    // If the input could read itself, what the visitor types would come back
    // in upper case as the new default, and the label would show it.
    await a.get('input').setValue('ada')
    await nextTick()
    expect(a.get('input').element.value).toBe('ada')
    expect(formDataValue(page, 1)).toBe('ada')
    expect(a.text()).toBe('For')
  })

  test('two default values reading each other settle', async () => {
    const {
      wrappers: [a, b],
      page,
    } = await mountElements([
      textInput(1, {
        default_value: { formula: "concat(get('form_data.2'), 'x')" },
      }),
      textInput(2, {
        default_value: { formula: "concat(get('form_data.1'), 'y')" },
      }),
    ])
    await nextTick()

    expect(a.get('input').element.value).toBe('x')
    expect(b.get('input').element.value).toBe('xy')
    expect(formDataValue(page, 1)).toBe('x')
    expect(formDataValue(page, 2)).toBe('xy')
  })

  test('choice options read an earlier input', async () => {
    const {
      wrappers: [a, choice],
    } = await mountElements([textInput(1), choiceOfInput1(2)])

    await a.get('input').setValue('one,two,three')
    await nextTick()
    expect(
      choice.vm.optionsResolved.map(({ value, name }) => [value, name])
    ).toEqual([
      ['one', 'one'],
      ['two', 'two'],
      ['three', 'three'],
    ])
  })

  test.each([
    { required: true, isValid: false },
    { required: false, isValid: true },
  ])(
    'a choice drops a value its options no longer have (required: $required)',
    async ({ required, isValid }) => {
      const {
        wrappers: [a, choice],
        page,
      } = await mountElements([textInput(1), choiceOfInput1(2, { required })])
      const entry = () =>
        store.getters['formData/getElementFormEntry'](page, '2')

      await a.get('input').setValue('one,two')
      await nextTick()
      await choice.vm.onSelectionChange('one')
      await nextTick()
      expect(entry()).toMatchObject({ value: 'one', isValid: true })

      await a.get('input').setValue('x,y')
      await nextTick()
      expect(entry()).toMatchObject({ value: null, isValid })
      expect(choice.vm.inputValue).toBe(null)
    }
  )

  test('a choice keeps a value its options still have', async () => {
    const {
      wrappers: [a, choice],
      page,
    } = await mountElements([
      textInput(1),
      choiceOfInput1(2, { required: true }),
    ])

    await a.get('input').setValue('one,two')
    await nextTick()
    await choice.vm.onSelectionChange('two')
    await nextTick()

    await a.get('input').setValue('two,three')
    await nextTick()
    expect(
      store.getters['formData/getElementFormEntry'](page, '2')
    ).toMatchObject({ value: 'two', isValid: true })
  })

  test('a multiple choice drops the values its options no longer have', async () => {
    const {
      wrappers: [a, choice],
      page,
    } = await mountElements([
      textInput(1),
      choiceOfInput1(2, { required: true, multiple: true }),
    ])
    const entry = () => store.getters['formData/getElementFormEntry'](page, '2')

    await a.get('input').setValue('one,two')
    await nextTick()
    await choice.vm.onSelectionChange(['one'])
    await nextTick()
    expect(entry()).toMatchObject({ value: ['one'], isValid: true })

    await a.get('input').setValue('x,y')
    await nextTick()
    expect(entry()).toMatchObject({ value: [], isValid: false })
  })

  test('a multiple choice keeps the values its options still have', async () => {
    const {
      wrappers: [a, choice],
      page,
    } = await mountElements([
      textInput(1),
      choiceOfInput1(2, { required: true, multiple: true }),
    ])
    const entry = () => store.getters['formData/getElementFormEntry'](page, '2')

    await a.get('input').setValue('one,two,three')
    await nextTick()
    await choice.vm.onSelectionChange(['one', 'two', 'three'])
    await nextTick()
    expect(entry()).toMatchObject({
      value: ['one', 'two', 'three'],
      isValid: true,
    })

    await a.get('input').setValue('one,three')
    await nextTick()
    expect(entry()).toMatchObject({ value: ['one', 'three'], isValid: true })
    expect(choice.vm.inputValue).toEqual(['one', 'three'])
  })

  test('a multiple choice goes back to its default value when none of its values is left', async () => {
    const {
      wrappers: [a, choice],
      page,
    } = await mountElements([
      textInput(1),
      choiceOfInput1(2, {
        multiple: true,
        default_value: { formula: "'x'" },
      }),
    ])

    await a.get('input').setValue('one,two,x')
    await nextTick()
    await choice.vm.onSelectionChange(['one', 'two'])
    await nextTick()
    expect(formDataValue(page, 2)).toEqual(['one', 'two'])

    await a.get('input').setValue('x,y')
    await nextTick()
    expect(formDataValue(page, 2)).toEqual(['x'])
  })

  test('a choice default value becomes valid once its options have it', async () => {
    const {
      wrappers: [a],
      page,
    } = await mountElements([
      textInput(1),
      choiceOfInput1(2, { required: true, default_value: { formula: "'x'" } }),
    ])
    const entry = () => store.getters['formData/getElementFormEntry'](page, '2')
    expect(entry()).toMatchObject({ value: 'x', isValid: false })

    await a.get('input').setValue('x,y')
    await nextTick()
    expect(entry()).toMatchObject({ value: 'x', isValid: true })

    await a.get('input').setValue('y,z')
    await nextTick()
    expect(entry()).toMatchObject({ value: 'x', isValid: false })
  })

  /** A choice with several values whose options are one, two and three. */
  const multipleChoice = (id, overrides = {}) =>
    choiceOfInput1(id, {
      multiple: true,
      option_type: 'manual',
      options: ['one', 'two', 'three'].map((value, index) => ({
        id: index + 1,
        value,
        name: value,
      })),
      ...overrides,
    })

  test.each([
    {
      reads: 'its default value reads',
      choice: { default_value: { formula: "get('form_data.1')" } },
      input1: 'one',
    },
    {
      reads: 'its options read',
      choice: { option_type: 'formulas', options: [] },
      input1: 'one,two,three',
    },
  ])(
    'a multiple choice keeps its values when an earlier input changes that is not the one $reads',
    async ({ choice: overrides, input1 }) => {
      const {
        wrappers: [a, b, choice],
        page,
      } = await mountElements([
        textInput(1),
        textInput(2),
        multipleChoice(3, overrides),
      ])

      await a.get('input').setValue(input1)
      await nextTick()
      await choice.vm.onSelectionChange(['one', 'three'])
      await nextTick()
      expect(formDataValue(page, 3)).toEqual(['one', 'three'])

      await b.get('input').setValue('hello')
      await nextTick()
      expect(formDataValue(page, 3)).toEqual(['one', 'three'])
      expect(choice.vm.inputValue).toEqual(['one', 'three'])
    }
  )

  test('a multiple choice keeps the values the visitor chose when its default value changes', async () => {
    const {
      wrappers: [a, choice],
      page,
    } = await mountElements([
      textInput(1),
      multipleChoice(2, { default_value: { formula: "get('form_data.1')" } }),
    ])

    await a.get('input').setValue('one')
    await nextTick()
    expect(formDataValue(page, 2)).toEqual(['one'])
    await choice.vm.onSelectionChange(['one', 'three'])
    await nextTick()
    expect(formDataValue(page, 2)).toEqual(['one', 'three'])

    await a.get('input').setValue('two')
    await nextTick()
    expect(formDataValue(page, 2)).toEqual(['one', 'three'])
  })

  test('a multiple record selector keeps the values the visitor chose when an earlier input changes', async () => {
    const {
      wrappers: [a, b, recordSelector],
      page,
    } = await mountElements([
      textInput(1),
      textInput(2),
      {
        id: 3,
        type: 'record_selector',
        data_source_id: null,
        items_per_page: 5,
        label: { formula: '' },
        default_value: { formula: "get('form_data.1')" },
        placeholder: { formula: '' },
        option_name_suffix: { formula: '' },
        required: false,
        multiple: true,
        styles: {},
      },
    ])

    await a.get('input').setValue('1,2')
    await flushPromises()
    expect(formDataValue(page, 3)).toEqual([1, 2])
    await recordSelector.vm.onSelectionChange([1, 3])
    await nextTick()
    expect(formDataValue(page, 3)).toEqual([1, 3])

    await b.get('input').setValue('hello')
    await flushPromises()
    expect(formDataValue(page, 3)).toEqual([1, 3])

    // Nor when the input its default value reads changes, as the visitor
    // chose these values.
    await a.get('input').setValue('4')
    await flushPromises()
    expect(formDataValue(page, 3)).toEqual([1, 3])
  })

  test('a rating input value reads an earlier input only', async () => {
    const value = { formula: "get('form_data.2')" }
    const { wrappers, page } = await mountElements([
      ratingInput(1, { value }),
      textInput(2),
      ratingInput(3, { value }),
    ])

    await wrappers[1].get('input').setValue('3')
    await nextTick()
    expect(formDataValue(page, 3)).toBe(3)
    expect(formDataValue(page, 1)).toBe(0)
  })

  test('a date picker left unchanged still follows its default value', async () => {
    const {
      wrappers: [a, picker],
      page,
    } = await mountElements([
      textInput(1),
      {
        id: 2,
        type: 'datetime_picker',
        label: { formula: '' },
        default_value: { formula: "get('form_data.1')" },
        required: false,
        date_format: 'ISO',
        include_time: false,
        time_format: '24',
        styles: {},
      },
    ])
    const dateInput = () => picker.get('input')

    await a.get('input').setValue('2024-04-25')
    await nextTick()
    expect(dateInput().element.value).toBe('2024-04-25')

    // The visitor goes through the picker without changing its date.
    await dateInput().trigger('blur')
    await nextTick()
    await a.get('input').setValue('2024-04-26')
    await nextTick()
    expect(dateInput().element.value).toBe('2024-04-26')

    // Then picks another date, which is kept.
    await dateInput().setValue('2024-05-01')
    await dateInput().trigger('blur')
    await nextTick()
    await a.get('input').setValue('2024-04-27')
    await nextTick()
    expect(dateInput().element.value).toBe('2024-05-01')
    expect(formDataValue(page, 2).toJSON()).toBe('2024-05-01')
  })

  const durationInput = (id, overrides = {}) => ({
    id,
    type: 'duration_input',
    duration_format: 'h:mm',
    label: { formula: '' },
    default_value: { formula: '' },
    placeholder: { formula: '' },
    required: false,
    styles: {},
    ...overrides,
  })

  test('a duration input follows its default value until the visitor types in it', async () => {
    const {
      wrappers: [a, duration],
      page,
    } = await mountElements([
      textInput(1),
      durationInput(2, { default_value: { formula: "get('form_data.1')" } }),
    ])
    const durationField = () => duration.get('input')

    await a.get('input').setValue('1:00')
    await nextTick()
    expect(durationField().element.value).toBe('1:00')
    expect(formDataValue(page, 2)).toBe(3600)

    // The visitor goes through the input without changing it.
    await durationField().trigger('blur')
    await nextTick()
    await a.get('input').setValue('2:00')
    await nextTick()
    expect(durationField().element.value).toBe('2:00')
    expect(formDataValue(page, 2)).toBe(7200)

    // Then types a duration, which is kept.
    await durationField().setValue('2:30')
    await nextTick()
    await a.get('input').setValue('3:00')
    await nextTick()
    expect(durationField().element.value).toBe('2:30')
    expect(formDataValue(page, 2)).toBe(9000)
  })

  test('a duration input still follows its default value in the editor after typing in it', async () => {
    const {
      wrappers: [a, duration],
    } = await mountElements(
      [
        textInput(1),
        durationInput(2, { default_value: { formula: "get('form_data.1')" } }),
      ],
      'editing'
    )

    await duration.get('input').setValue('2:30')
    await nextTick()

    await a.get('input').setValue('3:00')
    await nextTick()
    expect(duration.get('input').element.value).toBe('3:00')
  })

  const inColumns = (child, moved) =>
    [moved, !moved].map((has, column) =>
      h('div', { key: column }, has ? [child] : [])
    )

  const inLastColumn = (child, removed) =>
    (removed ? [0, 1] : [0, 1, 2]).map((column, _, columns) =>
      h('div', { key: column }, column === columns.at(-1) ? [child] : [])
    )

  const LoadingElement = defineComponent({
    async setup() {
      return () => h('span')
    },
  })

  test.each([
    {
      element: multipleChoice(1, { default_value: { formula: "'two'" } }),
      value: ['two'],
      mode: 'editing',
      when: 'moved to an earlier column',
      host: inColumns,
    },
    {
      element: textInput(1, { default_value: { formula: "'Ana Kowalska'" } }),
      value: 'Ana Kowalska',
      mode: 'editing',
      when: 'moved to an earlier column',
      host: inColumns,
    },
    {
      element: multipleChoice(1, { default_value: { formula: "'two'" } }),
      value: ['two'],
      mode: 'editing',
      when: 'its column is removed',
      host: inLastColumn,
    },
    {
      element: multipleChoice(1, { default_value: { formula: "'two'" } }),
      value: ['two'],
      mode: 'public',
      when: 'a loading next page shows it again',
      host: (child, next) =>
        h(Suspense, null, {
          default: () =>
            h('div', { key: next }, [child, next ? h(LoadingElement) : null]),
        }),
    },
  ])(
    'a $element.type keeps its value when $when',
    async ({ element, value, mode, host }) => {
      const changed = ref(false)
      const { page } = await mountElements([element], mode, (component) =>
        defineComponent({
          props: ['element'],
          render() {
            return host(h(component, { element: this.element }), changed.value)
          },
        })
      )

      changed.value = true
      await flushPromises()

      expect(formDataValue(page, 1)).toEqual(value)
    }
  )
})
