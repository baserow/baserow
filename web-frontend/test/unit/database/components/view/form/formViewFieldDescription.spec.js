import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import FormViewField from '@baserow/modules/database/components/view/form/FormViewField'
import FormViewFieldSingleSelectRadios from '@baserow/modules/database/components/view/form/FormViewFieldSingleSelectRadios'

// Stub the description editor: the toggle/save behavior is covered by
// formViewDescription.spec.js, here we only check how FormViewField wires it up.
const FormViewDescriptionStub = {
  name: 'FormViewDescription',
  props: {
    value: { type: String, default: '' },
    readOnly: { type: Boolean, default: false },
    placeholder: { type: String, default: '' },
  },
  emits: ['change'],
  template: '<div class="form-view-description-stub"></div>',
}

describe('FormViewField', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const field = {
    id: 1,
    name: 'Name',
    type: 'text',
    _: { type: { iconClass: '' } },
  }

  const mountComponent = (fieldOptions = {}, fieldValues = {}) =>
    testApp.mount(FormViewField, {
      props: {
        database: { workspace: { id: 1 } },
        table: { id: 1 },
        view: { slug: 'abc' },
        field: { ...field, ...fieldValues },
        fields: [field],
        fieldOptions: {
          description: '**bold**',
          conditions: [],
          condition_groups: [],
          ...fieldOptions,
        },
        readOnly: false,
      },
      global: { stubs: { FormViewDescription: FormViewDescriptionStub } },
    })

  test('forwards the stored markdown description to the editor', async () => {
    const wrapper = await mountComponent({ description: '**bold**' })
    const description = wrapper.findComponent(FormViewDescriptionStub)
    expect(description.exists()).toBe(true)
    expect(description.props('value')).toBe('**bold**')
  })

  test('does not render the description for an unselected field with no description', async () => {
    const wrapper = await mountComponent({ description: '' })
    // v-if keeps the description out of the DOM until the field is selected.
    expect(wrapper.findComponent(FormViewDescriptionStub).exists()).toBe(false)
    await wrapper.find('.form-view__field').trigger('click')
    expect(wrapper.findComponent(FormViewDescriptionStub).exists()).toBe(true)
  })

  test('emits updated-field-options with markdown when the editor changes', async () => {
    const wrapper = await mountComponent({ description: '' })
    await wrapper.find('.form-view__field').trigger('click')
    const description = wrapper.findComponent(FormViewDescriptionStub)
    description.vm.$emit('change', 'See [docs](https://baserow.io)')
    await wrapper.vm.$nextTick()

    const events = wrapper.emitted('updated-field-options')
    expect(events).toBeTruthy()
    expect(events[events.length - 1][0]).toEqual({
      description: 'See [docs](https://baserow.io)',
    })
  })

  const changeFieldOptions = async (wrapper, values) => {
    const fieldOptions = { ...wrapper.props('fieldOptions'), ...values }
    await wrapper.setProps({ fieldOptions })
    await flushPromises()
  }

  test('renaming a question keeps its sample answer', async () => {
    const wrapper = await mountComponent({}, { type: 'boolean' })
    const checkbox = wrapper.find('input[type="checkbox"]')
    await checkbox.setValue(true)
    await changeFieldOptions(wrapper, { name: 'Do you agree?' })

    expect(checkbox.attributes('aria-label')).toBe('Do you agree?')
    expect(checkbox.element.checked).toBe(true)
  })

  test('moving or renaming a question keeps the number still being typed', async () => {
    const wrapper = await mountComponent(
      { order: 1 },
      { type: 'number', number_decimal_places: 0, number_separator: '' }
    )
    const input = wrapper.find('.form-view__field-inner input[type="text"]')
    await input.trigger('focus')
    await input.setValue('42')
    await changeFieldOptions(wrapper, { order: 2 })
    expect(input.element.value).toBe('42')
    await changeFieldOptions(wrapper, { name: 'Your age' })
    expect(input.element.value).toBe('42')
  })

  test('a moved or renamed select question keeps its sample answer, taking the picked option off clears it', async () => {
    const options = [
      { id: 1, value: 'Small', color: 'blue' },
      { id: 2, value: 'Large', color: 'red' },
    ]
    const wrapper = await mountComponent(
      {
        order: 1,
        field_component: 'radios',
        include_all_select_options: false,
        allowed_select_options: [1, 2],
      },
      { type: 'single_select', select_options: options }
    )
    const radios = wrapper.findComponent(FormViewFieldSingleSelectRadios)
    radios.vm.$emit('update', options[1])
    await flushPromises()
    await changeFieldOptions(wrapper, {
      order: 2,
      name: 'Your size',
      allowed_select_options: [1, 2],
    })
    expect(radios.props('value')).toEqual(options[1])
    await changeFieldOptions(wrapper, { allowed_select_options: [1] })
    expect(radios.props('value')).toBeNull()
  })
})
