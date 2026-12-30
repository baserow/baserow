import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import RowCreateModal from '@baserow/modules/database/components/row/RowCreateModal'
import { populateField } from '@baserow/modules/database/store/field'

describe('RowCreateModal', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const database = { id: 1, workspace: { id: 1 } }
  const table = { id: 1 }

  const buildFields = () => {
    const registry = testApp.getRegistry()
    return [
      { id: 1, name: 'Name', type: 'text', primary: true, text_default: '' },
      {
        id: 2,
        name: 'URL',
        type: 'url',
        primary: false,
        description: 'Include the protocol',
      },
    ].map((field) => populateField(field, registry))
  }

  const mountModal = async (fields = buildFields()) => {
    const wrapper = await testApp.mount(RowCreateModal, {
      props: {
        database,
        table,
        view: null,
        visibleFields: fields,
        hiddenFields: [],
        allFieldsInTable: fields,
        canModifyFields: false,
      },
      global: { stubs: { FieldContext: true } },
    })
    await wrapper.vm.show()
    await flushPromises()
    return { wrapper, fields }
  }

  const getModalField = (wrapper, type) =>
    wrapper
      .findAllComponents({ name: 'RowEditModalField' })
      .find((component) => component.props('field').type === type)

  test('Enter edits a number without creating a row with its old value', async () => {
    const field = populateField(
      { id: 1, name: 'Budget', type: 'number', number_default: '12' },
      testApp.getRegistry()
    )
    const { wrapper } = await mountModal([field])
    const input = getModalField(wrapper, 'number').get('input')
    input.element.focus()
    await input.setValue('34')
    const enter = new KeyboardEvent('keydown', {
      key: 'Enter',
      bubbles: true,
      cancelable: true,
    })
    input.element.dispatchEvent(enter)
    await input.trigger('keyup', { key: 'Enter' })
    expect(enter.defaultPrevented).toBe(true)
    expect(wrapper.emitted('created')).toBeUndefined()

    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('created')[0][0].row.field_1.toString()).toBe('34')
  })

  test('does not pre-validate fields when the modal is opened', async () => {
    const { wrapper } = await mountModal()

    const urlField = getModalField(wrapper, 'url')
    const nameField = getModalField(wrapper, 'text')
    for (const field of [nameField, urlField]) {
      const input = field.get('input')
      expect(field.get('label').attributes('for')).toBe(input.attributes('id'))
      expect(field.get('#' + input.attributes('aria-labelledby')).text()).toBe(
        field.props('field').name
      )
    }
    expect(nameField.get('input').attributes('id')).not.toBe(
      urlField.get('input').attributes('id')
    )
    expect(urlField.find('.control__messages--error').exists()).toBe(false)
  })

  test('emits created when all field values are valid', async () => {
    const { wrapper } = await mountModal()

    wrapper.vm.create()
    await flushPromises()

    expect(wrapper.emitted('created')).toHaveLength(1)
  })

  test('shows the error and blocks creation for an invalid value', async () => {
    const { wrapper } = await mountModal()

    const urlField = getModalField(wrapper, 'url')
    const input = urlField.find('input')
    await input.trigger('focus')
    await input.setValue('not a valid url')
    await input.trigger('blur')
    await flushPromises()

    expect(urlField.find('.control__messages--error').exists()).toBe(true)

    wrapper.vm.create()
    await flushPromises()

    expect(wrapper.emitted('created')).toBeUndefined()
  })

  test('clears the URL error while keeping the field description', async () => {
    const { wrapper } = await mountModal()
    const field = getModalField(wrapper, 'url')
    const input = field.get('input')
    await input.trigger('focus')
    await input.setValue('invalid url')
    await input.trigger('blur')
    const helper = field.get('[hidden]').attributes('id')
    const error = field.get('.control__messages--error').attributes('id')
    expect(input.attributes('aria-invalid')).toBe('true')
    expect(input.attributes('aria-describedby')).toBe(`${helper} ${error}`)
    expect(
      getModalField(wrapper, 'text').get('input').attributes('aria-invalid')
    ).toBeUndefined()
    await input.trigger('focus')
    await input.setValue('https://example.com')
    expect(input.attributes('aria-invalid')).toBeUndefined()
    expect(input.attributes('aria-describedby')).toBe(helper)
  })
})
