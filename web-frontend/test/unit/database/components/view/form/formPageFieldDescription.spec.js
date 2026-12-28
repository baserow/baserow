import { TestApp } from '@baserow/test/helpers/testApp'
import FormPageField from '@baserow/modules/database/components/view/form/FormPageField'

// Read-only stub: exposes the markdown handed to the editor so we can assert it is
// forwarded for rendering (the real editor parses markdown; tiptap is out of scope
// here). FormPageField renders through FormViewDescription's read-only branch; the
// stub is applied deeply, so it replaces the editor inside it.
const RichTextEditorStub = {
  name: 'RichTextEditor',
  props: {
    modelValue: { type: [String, Object], default: '' },
    editable: { type: Boolean, default: true },
  },
  template:
    '<div class="rich-text-editor-stub" :data-editable="editable">{{ modelValue }}</div>',
}

describe('FormPageField description render', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const baseField = {
    field: { id: 1, name: 'Name', type: 'text' },
    name: 'Your name',
    field_component: 'default',
    required: false,
    _: { touched: false },
  }

  const mountComponent = (description) =>
    testApp.mount(FormPageField, {
      props: {
        slug: 'abc',
        value: '',
        field: { ...baseField, description },
      },
      global: { stubs: { RichTextEditor: RichTextEditorStub } },
    })

  test('renders the description read-only through the editor', async () => {
    const wrapper = await mountComponent('**bold**')
    const input = wrapper.get('input')
    expect(wrapper.get('label').attributes('for')).toBe(input.attributes('id'))
    expect(wrapper.get('#' + input.attributes('aria-labelledby')).text()).toBe(
      'Your name'
    )
    expect(input.attributes('aria-describedby')).toBe(
      wrapper.get('.form-view__field-description').attributes('id')
    )
    const editor = wrapper.findComponent(RichTextEditorStub)
    expect(editor.exists()).toBe(true)
    expect(editor.props('editable')).toBe(false)
    expect(editor.props('modelValue')).toBe('**bold**')
  })

  test('renders nothing when there is no description', async () => {
    const wrapper = await mountComponent('')
    expect(wrapper.findComponent(RichTextEditorStub).exists()).toBe(false)
  })

  test('forwards legacy plain-text descriptions unchanged (backward compat)', async () => {
    const wrapper = await mountComponent('Just plain text')
    expect(wrapper.findComponent(RichTextEditorStub).props('modelValue')).toBe(
      'Just plain text'
    )
  })

  test('uses the public field name for both parts of a date with time', async () => {
    const wrapper = await testApp.mount(FormPageField, {
      props: {
        slug: 'abc',
        value: null,
        field: {
          ...baseField,
          name: 'Visit',
          description: 'Local time',
          required: true,
          _: { touched: true },
          field: {
            id: 1,
            name: 'Internal name',
            type: 'date',
            date_include_time: true,
            date_format: 'ISO',
            date_time_format: '24',
            date_force_timezone: null,
          },
        },
      },
      global: {
        stubs: { RichTextEditor: RichTextEditorStub, DatePicker: true },
      },
    })
    const inputs = wrapper.findAll('input')
    expect(inputs).toHaveLength(2)
    expect(inputs[0].attributes('id')).not.toEqual(inputs[1].attributes('id'))
    expect(wrapper.get('label').attributes('for')).toBe(
      inputs[0].attributes('id')
    )
    const description = wrapper
      .get('.form-view__field-description')
      .attributes('id')
    for (const input of inputs) {
      expect(input.attributes('aria-invalid')).toBe('true')
      const [hint, error] = input.attributes('aria-describedby').split(' ')
      expect(hint).toBe(description)
      expect(wrapper.get('#' + error).text()).toBe('error.requiredField')
      const ids = input.attributes('aria-labelledby').split(' ')
      expect(wrapper.get('#' + ids[0]).text()).toBe('Visit')
      expect(ids).toHaveLength(2)
    }
    expect(inputs[0].attributes('aria-labelledby')).not.toBe(
      inputs[1].attributes('aria-labelledby')
    )
  })

  test('links public radio group errors and keeps option labels intact', async () => {
    const wrapper = await testApp.mount(FormPageField, {
      props: {
        slug: 'abc',
        value: null,
        field: {
          ...baseField,
          field_component: 'radios',
          name: 'Pick a colour',
          required: true,
          _: { touched: true },
          field: {
            id: 1,
            name: 'Colour',
            type: 'single_select',
            select_options: [{ id: 1, value: 'Green' }],
          },
        },
      },
    })
    const group = wrapper.get('[role="group"]')
    expect(wrapper.get('#' + group.attributes('aria-labelledby')).text()).toBe(
      'Pick a colour'
    )
    expect(group.attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('#' + group.attributes('aria-describedby')).text()).toBe(
      'error.requiredField'
    )
    expect(group.text()).toContain('Green')
    await wrapper.setProps({ value: { id: 1, value: 'Green' } })
    expect(group.attributes('aria-describedby')).toBeUndefined()
    expect(group.attributes('aria-invalid')).toBeUndefined()
  })
})
