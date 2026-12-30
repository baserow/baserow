import { TestApp } from '@baserow/test/helpers/testApp'
import RowEditFieldFormula from '@baserow/modules/database/components/row/RowEditFieldFormula'
import RowEditFieldNumber from '@baserow/modules/database/components/row/RowEditFieldNumber'
import FormPageField from '@baserow/modules/database/components/view/form/FormPageField'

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

  test('Enter commits the number before a public form can submit', async () => {
    const wrapper = await app.mount(FormPageField, {
      props: {
        slug: 'test',
        value: null,
        field: {
          name: 'Cost',
          field: { id: 1, type: 'number', number_decimal_places: 2 },
          _: { touched: false },
        },
      },
    })
    const input = wrapper.get('input')
    input.element.focus()
    await input.setValue('42.50')
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(document.activeElement).toBe(input.element)
    expect(wrapper.emitted('input')).toBeUndefined()

    const enter = new KeyboardEvent('keydown', {
      key: 'Enter',
      bubbles: true,
      cancelable: true,
    })
    input.element.dispatchEvent(enter)
    await input.trigger('keyup', { key: 'Enter' })

    expect(enter.defaultPrevented).toBe(true)
    expect(document.activeElement).not.toBe(input.element)
    expect(wrapper.emitted('input')).toHaveLength(1)
    expect(wrapper.emitted('input')[0][0].toString()).toBe('42.5')
  })

  test('read-only numeric formulas show NaN distinctly from an empty result', async () => {
    const wrapper = await app.mount(RowEditFieldFormula, {
      props: {
        field: { id: 1, type: 'formula', formula_type: 'number' },
        workspaceId: 0,
        readOnly: true,
        value: 'NaN',
      },
    })
    const input = wrapper.get('input')
    expect(input.element.value).toBe('NaN')
    await wrapper.setProps({ value: null })
    expect(input.element.value).toBe('')
    await wrapper.setProps({ value: 'NaN' })
    expect(input.element.value).toBe('NaN')
  })

  test('an invalid edit does not follow navigation to a row with the same value', async () => {
    const { wrapper, input } = await edit('42.00', localized)
    await wrapper.setProps({ row: { id: 1 } })
    await input.trigger('focus')
    await input.setValue('abc')
    await input.trigger('blur')
    expect(wrapper.text()).toContain('fieldErrors.invalidNumber')

    await wrapper.setProps({ row: { id: 2 } })
    expect(input.element.value).toBe('€42,00 EUR')
    expect(wrapper.text()).not.toContain('fieldErrors.invalidNumber')
    expect(wrapper.emitted('update')).toBeUndefined()
  })

  test.each([
    [' 42 ', '', '42'],
    [' -12.5 ', '', '-12.5'],
    ['1,234', '', '1234'],
    ['1,234,567.89', '', '1234567.89'],
    ['1,234.56', '', '1234.56'],
    ['1 234.56', '', '1234.56'],
    ['1\u00a0234,56', 'SPACE_COMMA', '1234.56'],
    ['1\u202f234,56 €', 'PERIOD_COMMA', '1234.56'],
    ['-$1,234.50', 'COMMA_PERIOD', '-1234.5'],
    ['€ 1.234,50', 'PERIOD_COMMA', '1234.5'],
    ['42 USD', '', '42'],
    ['12.5 kg', '', '12.5'],
    ['42kg', '', '42'],
    ['USD 1 234.5', 'SPACE_PERIOD', '1234.5'],
  ])(
    'accepts a pasted amount %s in a %s field',
    async (draft, separator, expected) => {
      const { wrapper, input } = await edit(null, {
        number_separator: separator,
      })
      await input.setValue(draft)
      await input.trigger('blur')
      expect(wrapper.emitted('update')).toHaveLength(1)
      expect(wrapper.emitted('update')[0][0].toString()).toBe(expected)
    }
  )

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

  test.each([
    'abc',
    '1a2',
    '-',
    '.',
    '  ',
    '1.2.3',
    '12,34',
    '1 23',
    '1.234,56',
    'abc42',
    '42oops',
    '42 43',
    '£',
    '1e3',
    '1,234 567',
    '1.23 4',
    '42-',
    '1,234.5.6',
  ])(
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

  test('a configured prefix and suffix are stripped only once', async () => {
    const { wrapper, input } = await edit('12.50', {
      number_prefix: ' lot 1: ',
      number_suffix: ' m² ',
    })
    await input.setValue(' lot 1: 1,234.50 m² ')
    await input.trigger('blur')
    expect(wrapper.emitted('update')[0][0].toString()).toBe('1234.5')
  })

  test.each(['42.00', '-42.00'])(
    'a minus sign in the configured prefix does not change %s on blur',
    async (value) => {
      const { wrapper, input } = await edit(value, { number_prefix: '-' })
      await input.trigger('blur')
      expect(wrapper.emitted('update')).toBeUndefined()
      expect(wrapper.text()).not.toContain('fieldErrors.invalidNumber')
    }
  )

  test('a forbidden minus sign never turns into a positive number', async () => {
    const { wrapper, input } = await edit('42', { number_negative: false })
    await input.setValue('-12 kg')
    await input.trigger('blur')
    expect(wrapper.emitted('update')).toBeUndefined()
    expect(wrapper.text()).toContain('fieldErrors.invalidNumber')
  })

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

  test.each([
    ['number_prefix', '1'],
    ['number_suffix', '1'],
    ['number_prefix', '1 '],
    ['number_suffix', ' 1'],
  ])(
    'a numeric %s "%s" alone cannot change the stored value',
    async (option, affix) => {
      const { wrapper, input } = await edit('42.00', { [option]: affix })
      await input.setValue(affix)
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
