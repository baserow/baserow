import { TestApp } from '@baserow/test/helpers/testApp'
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'

test('selects a calendar day when the input has an invalid draft', async () => {
  const app = new TestApp()
  try {
    const wrapper = await app.mount(DateFilterInput, {
      props: { modelValue: '2024-02-28', dateFormat: 'EU' },
      global: {
        stubs: {
          DatePicker: {
            template: '<button @click="chooseDay">29</button>',
            emits: ['update:modelValue'],
            methods: {
              chooseDay() {
                this.$emit('update:modelValue', new Date(2024, 1, 29))
              },
            },
          },
        },
      },
    })
    const input = wrapper.get('input')
    await input.setValue('30/02/2024')
    await input.trigger('blur')
    expect(wrapper.get('.form-input').classes()).toContain('form-input--error')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()

    await input.trigger('focus')
    await wrapper.get('.datepicker-context button').trigger('click')
    expect(input.element.value).toBe('29/02/2024')
    expect(wrapper.emitted('update:modelValue')).toEqual([['2024-02-29']])
  } finally {
    await app.afterEach()
  }
})
