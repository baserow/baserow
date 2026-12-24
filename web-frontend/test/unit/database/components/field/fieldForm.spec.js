import { TestApp } from '@baserow/test/helpers/testApp'
import FieldForm from '@baserow/modules/database/components/field/FieldForm'

describe('FieldForm', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
    vi.restoreAllMocks()
  })

  // Shallow: the real Dropdown registers a MutationObserver on a ref that
  // happy-dom never populates, and the type list is all this asserts on.
  const mountForm = async (defaultValues = {}, stubs = {}) =>
    testApp.mount(FieldForm, {
      shallow: true,
      propsData: {
        table: { id: 1 },
        view: null,
        primary: false,
        allFieldsInTable: [{ id: 1, type: 'text', name: 'Name' }],
        database: { id: 1, workspace: { id: 1 } },
        defaultValues,
      },
      global: { stubs },
    })

  const hideButtonType = () => {
    const buttonFieldType = testApp._app.$registry.get('field', 'button')
    vi.spyOn(buttonFieldType, 'isVisibleInDropdown').mockReturnValue(false)
  }

  test('a hidden field type is not listed when creating a field', async () => {
    hideButtonType()
    const wrapper = await mountForm()
    expect(Object.keys(wrapper.vm.fieldTypes)).not.toContain('button')
  })

  test('a visible field type is listed', async () => {
    const wrapper = await mountForm()
    expect(Object.keys(wrapper.vm.fieldTypes)).toContain('button')
  })

  test('a hidden field type is still listed while editing a field of that type', async () => {
    // Otherwise the dropdown has no item matching its own value and renders
    // blank. The button type is only a stand-in for any hidden type here.
    hideButtonType()
    const wrapper = await mountForm({ id: 5, type: 'button', label: 'Open' })
    expect(Object.keys(wrapper.vm.fieldTypes)).toContain('button')
  })

  test('the sub-form still saves after the form is closed mid save', async () => {
    const afterFieldSaved = vi.fn()
    const FieldButtonSubForm = {
      methods: { afterFieldSaved },
      template: '<div />',
    }
    const wrapper = await mountForm({ type: 'button' }, { FieldButtonSubForm })

    await wrapper.vm.submit()
    const form = wrapper.vm
    wrapper.unmount()
    await form.afterFieldSaved(7, {})

    expect(afterFieldSaved).toHaveBeenCalledWith(7, {})
  })

  test('a select field is only submitted once its choices are loaded', async () => {
    let answerLookup
    const lookup = new Promise((resolve) => (answerLookup = resolve))
    testApp.mock
      .onGet('/database/fields/5/unique_row_values/')
      .reply(() => lookup)
    const wrapper = await testApp.mount(FieldForm, {
      props: {
        table: { id: 1 },
        view: null,
        primary: false,
        allFieldsInTable: [],
        database: { id: 1, workspace: { id: 1 } },
        defaultValues: { id: 5, name: 'Stage', type: 'text' },
      },
      global: { stubs: { Dropdown: true, FieldConstraintsSubForm: true } },
    })
    wrapper.vm.$refs.fieldTypesDropdown.$emit(
      'update:modelValue',
      'single_select'
    )
    await vi.waitUntil(() => wrapper.find('.loading').exists())

    await wrapper.vm.submit()
    expect(wrapper.emitted('submitted')).toBeUndefined()

    answerLookup([200, { values: ['Open', 'Done'] }])
    await vi.waitUntil(() => !wrapper.find('.loading').exists())
    await wrapper.vm.submit()
    expect(wrapper.emitted('submitted')).toHaveLength(1)
    expect(wrapper.emitted('submitted')[0][0]).toMatchObject({
      type: 'single_select',
      select_options: [{ value: 'Open' }, { value: 'Done' }],
    })
  })
})
