import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditFieldNumber from '@baserow/modules/database/components/row/RowEditFieldNumber'

describe('RowEditFieldNumber', () => {
  let app
  beforeEach(() => {
    app = new TestApp()
  })
  afterEach(async () => {
    await app.afterEach()
  })

  const localized = {
    number_separator: 'PERIOD_COMMA',
    number_prefix: '€',
    number_suffix: ' EUR',
  }

  async function edit(value, options = {}, required = false) {
    const wrapper = await app.mount(RowEditFieldNumber, {
      props: {
        field: {
          id: 1,
          type: 'number',
          number_decimal_places: 2,
          number_negative: true,
          ...options,
        },
        workspaceId: 0,
        readOnly: false,
        value,
        required,
      },
    })
    const input = wrapper.get('input')
    await input.trigger('focus')
    return { wrapper, input }
  }

  test.each([42, '42.00', 0, null, ''])(
    'leaving %s untouched does not save',
    async (value) => {
      const { wrapper, input } = await edit(value)
      await input.trigger('blur')
      expect(wrapper.emitted('update')).toBeUndefined()
    }
  )

  test('equivalent localized values do not save or change on refocus', async () => {
    const { wrapper, input } = await edit('1234.50', localized)
    await input.setValue('€1.234,50 EUR')
    await input.trigger('blur')
    expect(input.element.value).toBe('€1.234,50 EUR')
    await input.trigger('focus')
    expect(input.element.value).toBe('€1234,50 EUR')
    await input.setValue('1234,5')
    await input.trigger('blur')
    expect(wrapper.emitted('update')).toBeUndefined()
  })

  test.each(['abc', '1a2', '-', '.', '  ', '1.2.3', '12,34'])(
    'invalid input %s does not clear or change the stored value',
    async (draft) => {
      const { wrapper, input } = await edit('42.00')
      await input.setValue('')
      await input.setValue(draft)
      await input.trigger('blur')
      expect(wrapper.emitted('update')).toBeUndefined()
      expect(wrapper.text()).toContain('fieldErrors.invalidNumber')
      expect(input.element.value).toBe(draft)
    }
  )

  test('a localized value can be corrected after invalid input', async () => {
    const { wrapper, input } = await edit(null, localized)
    await input.setValue('abc')
    await input.trigger('blur')
    await input.trigger('focus')
    await input.setValue('-€1.234,56 EUR')
    await input.trigger('blur')
    const updates = wrapper.emitted('update')
    expect(updates).toHaveLength(1)
    expect(updates[0][0].toString()).toBe('-1234.56')
    expect(updates[0][1]).toBeNull()
  })

  test.each(['number_prefix', 'number_suffix'])(
    'a numeric %s alone cannot clear the stored value',
    async (option) => {
      const { wrapper, input } = await edit('42.00', { [option]: '1' })
      await input.setValue('1')
      await input.trigger('blur')
      expect(wrapper.emitted('update')).toBeUndefined()
      expect(wrapper.text()).toContain('fieldErrors.invalidNumber')
    }
  )

  test('only an intentional, valid clear saves null', async () => {
    const { wrapper, input } = await edit(0)
    await input.setValue('')
    await input.trigger('blur')
    expect(wrapper.emitted('update')).toEqual([[null, 0]])
  })

  test('clearing a required number does not save', async () => {
    const { wrapper, input } = await edit('42.00', {}, true)
    await input.setValue('')
    await input.trigger('blur')
    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.text()).toContain('error.requiredField')
  })
})
