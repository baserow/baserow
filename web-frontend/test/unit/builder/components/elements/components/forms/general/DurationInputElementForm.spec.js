import { defineComponent, nextTick } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'

import DurationInputElementForm from '@baserow/modules/builder/components/elements/components/forms/general/DurationInputElementForm.vue'

const InjectedFormulaInputStub = defineComponent({
  name: 'InjectedFormulaInput',
  props: {
    modelValue: { type: Object, default: () => ({}) },
    placeholder: { type: String, default: '' },
  },
  template: '<div />',
})

const DropdownItemStub = defineComponent({
  name: 'DropdownItem',
  props: {
    name: { type: String, default: '' },
    value: { type: String, default: '' },
  },
  template: '<div />',
})

describe('DurationInputElementForm', () => {
  const mountComponent = (durationFormat = 'h:mm') => {
    return mountSuspended(DurationInputElementForm, {
      props: {
        defaultValues: {
          label: {},
          default_value: {},
          placeholder: {},
          required: false,
          duration_format: durationFormat,
          styles: {},
        },
      },
      global: {
        provide: {
          workspace: {},
          builder: { theme: {} },
          currentPage: {},
          elementPage: {},
          mode: 'editing',
        },
        stubs: {
          FormGroup: { template: '<div><slot /></div>' },
          InjectedFormulaInput: InjectedFormulaInputStub,
          CustomStyleButton: true,
          Checkbox: true,
          Dropdown: { template: '<div><slot /></div>' },
          DropdownItem: DropdownItemStub,
        },
      },
    })
  }

  test('labels the fractional second formats the way formulas write them', async () => {
    const wrapper = await mountComponent()

    const items = wrapper.findAllComponents(DropdownItemStub)
    expect(
      items.map((item) => [item.props('value'), item.props('name')])
    ).toEqual([
      ['h:mm', 'h:mm (1:23)'],
      ['h:mm:ss', 'h:mm:ss (1:23:40)'],
      ['h:mm:ss.s', 'h:mm:ss.f (1:23:40.0)'],
      ['h:mm:ss.ss', 'h:mm:ss.ff (1:23:40.00)'],
      ['h:mm:ss.sss', 'h:mm:ss.fff (1:23:40.000)'],
      ['d h', 'd h (1d 2h)'],
      ['d h:mm', 'd h:mm (1d 2:34)'],
      ['d h:mm:ss', 'd h:mm:ss (1d 2:34:56)'],
      ['d h mm', 'd h m (1d 2h 3m)'],
      ['d h mm ss', 'd h m s (1d 2h 3m 4s)'],
    ])

    wrapper.unmount()
  })

  test('hints the selected format example in the placeholder input', async () => {
    const wrapper = await mountComponent('d h')
    const placeholderInput = () =>
      wrapper.findAllComponents(InjectedFormulaInputStub)[2]

    expect(placeholderInput().props('placeholder')).toBe('1d 2h')

    wrapper.vm.values.duration_format = 'h:mm:ss'
    await nextTick()
    expect(placeholderInput().props('placeholder')).toBe('1:23:40')

    wrapper.unmount()
  })
})
