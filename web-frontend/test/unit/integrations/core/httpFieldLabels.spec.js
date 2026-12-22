import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import AutomationBuilderFormulaInput from '@baserow/modules/automation/components/AutomationBuilderFormulaInput'
import CoreResponseServiceForm from '@baserow/modules/integrations/core/components/services/CoreResponseServiceForm'
import HTTPKeyValueList from '@baserow/modules/integrations/core/components/services/HTTPKeyValueList'

describe('HTTP field labels', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(() => testApp.afterEach())

  test.each([
    ['response', 'header'],
    ['header', 'header'],
    ['param', 'param'],
    ['form', 'form'],
  ])(
    'distinguishes %s names from their editable formula values',
    async (kind, label) => {
      const rows = ['Content-Type', 'Accept'].map((key, id) => ({
        id,
        key,
        value: { formula: '', mode: 'simple' },
      }))
      const response = kind === 'response'
      const wrapper = await testApp.mount(
        response ? CoreResponseServiceForm : HTTPKeyValueList,
        {
          props: response
            ? { defaultValues: { headers: rows } }
            : { keyPrefix: kind, addLabel: 'Add', modelValue: rows },
          global: {
            provide: {
              formulaComponent: AutomationBuilderFormulaInput,
              dataProvidersAllowed: [],
              applicationContext: {},
            },
            mocks: {
              $t: (key, params) =>
                params?.number ? `${key} ${params.number}` : key,
            },
          },
        }
      )
      await flushPromises()
      const names = wrapper.findAll('input.form-input__input')
      const values = wrapper.findAll('[contenteditable="true"]')
      expect(names).toHaveLength(2)
      expect(values).toHaveLength(2)
      for (const [index, name] of names.entries()) {
        expect(name.attributes('aria-label')).toBe(
          `httpKeyValueList.${label}Name ${index + 1}`
        )
        expect(values[index].attributes('aria-label')).toBe(
          `httpKeyValueList.${label}Value ${index + 1}`
        )
        expect(values[index].attributes('aria-labelledby')).toBeUndefined()
      }
      if (response) {
        await names[1].setValue('Invalid name')
        await names[1].trigger('blur')
        await flushPromises()
        const errorId = names[1].attributes('aria-describedby')
        expect(wrapper.findAll('#' + errorId)).toHaveLength(1)
        expect(wrapper.get('#' + errorId).text()).toBe(
          'coreResponseServiceForm.nameFieldInvalid'
        )
        expect(names[0].attributes('aria-describedby')).toBeUndefined()
        expect(values[1].attributes('aria-describedby')).toBeUndefined()
        await names[1].setValue('Accept')
        expect(names[1].attributes('aria-describedby')).toBeUndefined()
      }
    }
  )
})
