import { mountSuspended } from '@nuxt/test-utils/runtime'
import { DOMWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ChoiceElement from '@baserow/modules/builder/components/elements/components/ChoiceElement.vue'

describe('ChoiceElement', () => {
  let testApp = null
  let store = null
  let wrappers = []

  beforeEach(() => {
    testApp = useNuxtApp()
    store = testApp.$store
  })

  afterEach(() => {
    wrappers.forEach((wrapper) => wrapper.unmount())
    wrappers = []
  })

  const mountComponent = async ({ props = {}, slots = {}, provide = {} }) => {
    const wrapper = await mountSuspended(ChoiceElement, {
      props: props,
      slots,
      global: { provide },
    })
    wrappers.push(wrapper)
    return wrapper
  }

  const mountComponentForElement = async (element) => {
    const page = { id: 1, elements: [], workflowActions: [] }
    const builder = { id: 1, theme: { primary_color: '#ccc' }, pages: [page] }
    const workspace = {}
    const mode = 'public'
    const applicationContext = { builder, page, mode, element }

    store.dispatch('element/forceCreate', { page, element })

    const elementType = store.$registry.get('element', 'choice')

    const defaultValue = element.multiple ? [] : null
    const payload = {
      value: defaultValue,
      type: elementType.formDataType(element),
      isValid: elementType.isValid(element, defaultValue, applicationContext),
      touched: false,
    }

    store.dispatch('formData/setFormData', {
      page,
      elementId: element.id,
      payload,
    })

    const wrapper = await mountComponent({
      props: {
        element,
      },
      provide: {
        builder,
        currentPage: page,
        elementPage: page,
        mode,
        applicationContext: { builder, page, mode, element },
        element,
        workspace,
      },
    })
    return wrapper
  }

  test('as default', async () => {
    const wrapper = await mountComponentForElement({
      id: 42,
      defaultValue: '1',
      type: 'choice',
      multiple: false,
      option_type: 'manual',
      show_as_dropdown: true,
      options: [],
      page_id: 1,
    })

    expect(wrapper.element).toMatchSnapshot()
  })

  test('as manual dropdown', async () => {
    const wrapper = await mountComponentForElement({
      id: 42,
      defaultValue: '1',
      type: 'choice',
      multiple: false,
      option_type: 'manual',
      show_as_dropdown: true,
      options: [
        { value: '1', name: 'First' },
        { value: '2', name: 'Second' },
      ],
      page_id: 1,
    })

    expect(wrapper.element).toMatchSnapshot()
  })

  test('as manual dropdown - values', async () => {
    const wrapper = await mountComponentForElement({
      id: 42,
      defaultValue: '1',
      type: 'choice',
      multiple: false,
      option_type: 'manual',
      show_as_dropdown: true,
      options: [
        { value: '', name: 'Foo Name' },
        { value: 'bar_name', name: 'Bar Name' },
        { value: null, name: 'Baz Name' },
      ],
      page_id: 1,
    })

    for (const [index, value] of ['', 'bar_name', 'Baz Name'].entries()) {
      await wrapper.get('.ab-dropdown__selected').trigger('click')
      await wrapper
        .findAll('.ab-dropdownitem__item-link')
        .at(index)
        .trigger('click')

      expect(
        wrapper
          .findComponent({ name: 'ABDropdown' })
          .emitted('update:modelValue')
          .at(-1)
      ).toEqual([value])
    }
  })

  test('as manual radio', async () => {
    const wrapper = await mountComponentForElement({
      id: 42,
      defaultValue: '1',
      type: 'choice',
      multiple: false,
      option_type: 'manual',
      show_as_dropdown: false,
      options: [
        { value: '1', name: 'First' },
        { value: '2', name: 'Second' },
      ],
      page_id: 1,
    })

    expect(wrapper.element).toMatchSnapshot()
  })

  test('as manual checkboxes', async () => {
    const wrapper = await mountComponentForElement({
      id: 42,
      defaultValue: '1',
      type: 'choice',
      multiple: true,
      option_type: 'manual',
      show_as_dropdown: false,
      options: [
        { value: '1', name: 'First' },
        { value: '2', name: 'Second' },
      ],
      page_id: 1,
    })

    expect(wrapper.element).toMatchSnapshot()
  })

  describe('with formula options', () => {
    const formulaOptionsElement = (overrides = {}) => ({
      id: 43,
      type: 'choice',
      multiple: false,
      option_type: 'formulas',
      show_as_dropdown: true,
      options: [],
      formula_value: { formula: "'a,b'" },
      formula_name: { formula: "'**A**,**B**'", format: 'markdown' },
      default_value: { formula: "'a'" },
      page_id: 1,
      ...overrides,
    })

    test('renders markdown option names in the dropdown', async () => {
      const wrapper = await mountComponentForElement(formulaOptionsElement())

      const items = wrapper.findAll('.ab-dropdownitem__item-name-text')
      expect(items.map((item) => item.find('strong').text())).toEqual([
        'A',
        'B',
      ])
      // The tooltip keeps the raw name.
      expect(items.map((item) => item.attributes('title'))).toEqual([
        '**A**',
        '**B**',
      ])
      // The selected option is rendered too, not shown as raw syntax.
      const selected = wrapper.find('.ab-dropdown__selected-text')
      expect(selected.find('strong').text()).toBe('A')
      expect(selected.text()).toBe('A')
    })

    test('commits the displayed label match with the default Tab action intact', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({
          label: { formula: "'Status'" },
          default_value: { formula: "''" },
          formula_name: {
            formula: "'Not started,In progress,**Completed**'",
            format: 'markdown',
          },
          formula_value: { formula: "'not-started,in-progress,complete'" },
        })
      )
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })
      const combobox = wrapper.get('[role="combobox"]')
      const listbox = wrapper.get('[role="listbox"]')
      const option = listbox.findAll('[role="option"]').at(2)
      const label = wrapper.get('.ab-form-group__label span')

      expect(label.text()).toBe('Status')
      expect(combobox.attributes('aria-labelledby')).toBe(
        label.attributes('id')
      )
      expect(combobox.attributes('aria-controls')).toBe(
        listbox.attributes('id')
      )

      await combobox.trigger('focusin')
      await combobox.trigger('keydown', { key: 'c' })

      expect(combobox.attributes('aria-expanded')).toBe('true')
      expect(combobox.attributes('aria-activedescendant')).toBe(
        option.attributes('id')
      )
      expect(option.text()).toBe('Completed')
      expect(option.classes()).toContain('hover')
      expect(dropdown.emitted('update:modelValue')).toBeUndefined()

      const tab = new KeyboardEvent('keydown', {
        key: 'Tab',
        bubbles: true,
        cancelable: true,
      })
      combobox.element.dispatchEvent(tab)
      await nextTick()

      expect(tab.defaultPrevented).toBe(false)
      expect(dropdown.emitted('update:modelValue')).toEqual([['complete']])
      expect(combobox.text()).toBe('Completed')
      expect(combobox.attributes('aria-expanded')).toBe('false')
      expect(combobox.attributes('aria-activedescendant')).toBeUndefined()
    })

    test('lists the selected options of a multiple dropdown', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({
          multiple: true,
          default_value: { formula: "'a,b'" },
        })
      )

      const selected = wrapper.find('.ab-dropdown__selected-text')
      expect(selected.findAll('strong').map((name) => name.text())).toEqual([
        'A',
        'B',
      ])
      expect(selected.text()).toBe('A, B')
    })

    test('keeps plain option names as they are', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({ formula_name: { formula: "'**A**,**B**'" } })
      )

      const items = wrapper.findAll('.ab-dropdownitem__item-name-text')
      expect(items.map((item) => item.text())).toEqual(['**A**', '**B**'])
      expect(wrapper.find('strong').exists()).toBe(false)
    })

    test('renders markdown option names as radios', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({ show_as_dropdown: false })
      )

      const labels = wrapper.findAll('.ab-radio__label')
      expect(labels.map((label) => label.find('strong').text())).toEqual([
        'A',
        'B',
      ])
    })

    test('renders markdown option names as checkboxes', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({ show_as_dropdown: false, multiple: true })
      )

      const labels = wrapper.findAll('.ab-checkbox__label')
      expect(labels.map((label) => label.find('strong').text())).toEqual([
        'A',
        'B',
      ])
    })

    test('never renders links in option names', async () => {
      const wrapper = await mountComponentForElement(
        formulaOptionsElement({
          formula_name: {
            formula: "'[A](https://baserow.io),B'",
            format: 'markdown',
          },
        })
      )

      expect(wrapper.find('a.ab-link').exists()).toBe(false)
      expect(wrapper.find('.ab-dropdownitem__item-name-text').text()).toBe(
        '[A](https://baserow.io)'
      )
    })
  })

  describe('single-select dropdown keyboard navigation', () => {
    const mountStatusChoice = (values = {}) =>
      mountComponentForElement({
        id: 46,
        type: 'choice',
        multiple: false,
        option_type: 'manual',
        required: false,
        show_as_dropdown: true,
        options: [
          { value: 'cancelled', name: 'Cancelled' },
          { value: 'completed', name: 'Completed' },
          { value: 'pending', name: 'Pending' },
        ],
        default_value: { formula: "'pending'" },
        page_id: 1,
        ...values,
      })

    const pressKeyAt = async (combobox, key, timeStamp) => {
      const event = new KeyboardEvent('keydown', { key, bubbles: true })
      Object.defineProperty(event, 'timeStamp', { value: timeStamp })
      combobox.element.dispatchEvent(event)
      await nextTick()
    }

    const activeText = (wrapper) => {
      const activeOptionId = wrapper
        .get('[role="combobox"]')
        .attributes('aria-activedescendant')
      return wrapper.get(`[id="${activeOptionId}"]`).text()
    }

    test('cycles through initials, matches a prefix, and resets it after a pause', async () => {
      const wrapper = await mountStatusChoice()
      const combobox = wrapper.get('[role="combobox"]')
      await combobox.trigger('focusin')

      await pressKeyAt(combobox, 'C', 100)
      expect(activeText(wrapper)).toBe('Cancelled')
      await pressKeyAt(combobox, 'c', 200)
      expect(activeText(wrapper)).toBe('Completed')
      await pressKeyAt(combobox, 'c', 300)
      expect(activeText(wrapper)).toBe('Cancelled')
      await pressKeyAt(combobox, 'o', 400)
      expect(activeText(wrapper)).toBe('Completed')
      await pressKeyAt(combobox, 'z', 450)
      expect(activeText(wrapper)).toBe('Completed')
      await pressKeyAt(combobox, 'c', 1100)
      expect(activeText(wrapper)).toBe('Cancelled')
      expect(combobox.text()).toBe('Pending')
    })

    test('uses spaces in a prefix and commits with Space after a pause', async () => {
      const wrapper = await mountStatusChoice({
        options: [
          { value: 'new-york', name: 'New York' },
          { value: 'new-jersey', name: 'New Jersey' },
        ],
        default_value: { formula: '' },
      })
      const combobox = wrapper.get('[role="combobox"]')
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

      await combobox.trigger('focusin')
      await pressKeyAt(combobox, 'n', 100)
      await pressKeyAt(combobox, 'e', 200)
      await pressKeyAt(combobox, 'w', 300)
      expect(activeText(wrapper)).toBe('New York')

      await pressKeyAt(combobox, ' ', 350)
      expect(combobox.attributes('aria-expanded')).toBe('true')
      expect(dropdown.emitted('update:modelValue')).toBeUndefined()
      await pressKeyAt(combobox, 'j', 400)
      expect(activeText(wrapper)).toBe('New Jersey')

      await pressKeyAt(combobox, ' ', 1000)
      expect(dropdown.emitted('update:modelValue')).toEqual([['new-jersey']])
      expect(combobox.text()).toBe('New Jersey')
      expect(combobox.attributes('aria-expanded')).toBe('false')
    })

    test('keeps mouse hover styling when the user switches from typing to the pointer', async () => {
      const wrapper = await mountStatusChoice()
      const combobox = wrapper.get('[role="combobox"]')
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

      await combobox.trigger('focusin')
      await combobox.trigger('keydown', { key: 'c' })
      expect(activeText(wrapper)).toBe('Cancelled')

      const completedOption = wrapper.findAll('[role="option"]').at(1)
      await completedOption
        .get('.ab-dropdownitem__item-link')
        .trigger('mousemove')
      expect(activeText(wrapper)).toBe('Completed')
      expect(completedOption.classes()).toContain('hover')

      await wrapper
        .findAll('[role="option"]')
        .at(0)
        .get('.ab-dropdownitem__item-link')
        .trigger('mousemove')
      expect(activeText(wrapper)).toBe('Cancelled')

      await combobox.trigger('keydown', { key: 'Tab' })
      expect(dropdown.emitted('update:modelValue')).toBeUndefined()
      expect(combobox.text()).toBe('Pending')
    })

    test.each(['Tab', 'Enter'])(
      '%s keeps the selected value when typeahead highlights it again',
      async (key) => {
        const wrapper = await mountStatusChoice()
        const combobox = wrapper.get('[role="combobox"]')
        const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

        await combobox.trigger('focusin')
        await combobox.trigger('keydown', { key: 'p' })
        expect(activeText(wrapper)).toBe('Pending')
        await combobox.trigger('keydown', { key })

        expect(dropdown.emitted('update:modelValue')).toBeUndefined()
        expect(combobox.text()).toBe('Pending')
        expect(combobox.attributes('aria-expanded')).toBe('false')
      }
    )

    test.each([
      ['Enter', 'Enter'],
      ['Space', ' '],
    ])(
      '%s keeps the selected value of an optional Choice',
      async (_keyName, key) => {
        const wrapper = await mountStatusChoice()
        const combobox = wrapper.get('[role="combobox"]')
        const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

        await combobox.trigger('focusin')
        expect(activeText(wrapper)).toBe('Pending')
        await combobox.trigger('keydown', { key })

        expect(dropdown.emitted('update:modelValue')).toBeUndefined()
        expect(combobox.text()).toBe('Pending')
        expect(combobox.attributes('aria-expanded')).toBe('false')
      }
    )

    test('clears an optional Choice when clicking the selected option', async () => {
      const wrapper = await mountStatusChoice()
      const combobox = wrapper.get('[role="combobox"]')
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })
      const selectedOption = '[role="option"][aria-selected="true"]'

      await combobox.trigger('focusin')
      await wrapper.get(selectedOption).trigger('click')

      expect(dropdown.emitted('update:modelValue')).toEqual([[null]])
      expect(wrapper.find(selectedOption).exists()).toBe(false)
      expect(combobox.attributes('aria-expanded')).toBe('false')
    })

    test('cancels on Escape or blur and commits an arrow selection on Shift+Tab', async () => {
      const wrapper = await mountStatusChoice()
      const combobox = wrapper.get('[role="combobox"]')
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

      await combobox.trigger('focusin')
      await combobox.trigger('keydown', { key: 'Tab' })
      await combobox.trigger('focusin')
      await combobox.trigger('keydown', { key: 'c' })
      await combobox.trigger('keydown', { key: 'Escape' })
      expect(combobox.attributes('aria-expanded')).toBe('false')

      await combobox.trigger('keydown', { key: 'c' })
      expect(combobox.attributes('aria-expanded')).toBe('true')
      await combobox.trigger('focusout', {
        relatedTarget: document.createElement('button'),
      })
      expect(combobox.attributes('aria-expanded')).toBe('false')
      expect(combobox.text()).toBe('Pending')
      expect(dropdown.emitted('update:modelValue')).toBeUndefined()

      await combobox.trigger('focusin')
      await combobox.trigger('keydown', { key: 'ArrowUp' })
      expect(activeText(wrapper)).toBe('Completed')
      await combobox.trigger('keydown', { key: 'Tab', shiftKey: true })
      expect(dropdown.emitted('update:modelValue')).toEqual([['completed']])
      expect(combobox.text()).toBe('Completed')
    })
  })

  describe('dropdown search', () => {
    const options = [
      { value: 'value-1', name: 'Alpha Supplier' },
      { value: 'value-2', name: 'Beta Supplier' },
      { value: 'value-3', name: 'Gamma Partner' },
    ]

    const mountSearchableChoice = (values = {}) =>
      mountComponentForElement({
        id: 42,
        type: 'choice',
        page_id: 1,
        multiple: false,
        show_as_dropdown: true,
        show_search: true,
        option_type: 'manual',
        default_value: { formula: '"value-1"' },
        options,
        ...values,
      })

    const search = async (wrapper, query) => {
      const input = wrapper.get('.select__search-input')
      await input.setValue(query)
      await input.trigger('keyup')
    }

    const visibleOptionNames = (wrapper) =>
      wrapper
        .findAll('.ab-dropdownitem__item:not(.hidden)')
        .map((item) => item.get('.ab-dropdownitem__item-name-text').text())

    test.each([
      [false, false],
      [true, false],
      [false, undefined],
      [true, undefined],
    ])(
      'has no search input for multiple=%s and show_search=%s',
      async (multiple, showSearch) => {
        const wrapper = await mountSearchableChoice({
          multiple,
          show_search: showSearch,
        })

        await wrapper.get('.ab-dropdown__selected').trigger('click')

        expect(wrapper.find('.select__search-input').exists()).toBe(false)
        expect(visibleOptionNames(wrapper)).toEqual(
          options.map(({ name }) => name)
        )
      }
    )

    test.each(['manual', 'formulas'])(
      'filters %s options using case-insensitive substrings without changing the selection',
      async (optionType) => {
        const wrapper = await mountSearchableChoice({
          option_type: optionType,
          formula_name: {
            formula: 'split("Alpha Supplier|Beta Supplier|Gamma Partner", "|")',
          },
          formula_value: { formula: 'split("value-1|value-2|value-3", "|")' },
        })
        const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

        await wrapper.get('.ab-dropdown__selected').trigger('click')
        await search(wrapper, 'TA supp')

        expect(visibleOptionNames(wrapper)).toEqual(['Beta Supplier'])
        expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
          'Alpha Supplier'
        )
        expect(dropdown.emitted('update:modelValue')).toBeUndefined()

        await wrapper
          .get('.ab-dropdownitem__item:not(.hidden) a')
          .trigger('click')

        expect(dropdown.emitted('update:modelValue')).toEqual([['value-2']])
        expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
          'Beta Supplier'
        )
      }
    )

    test('shows the empty state when nothing matches and restores options when cleared', async () => {
      const wrapper = await mountSearchableChoice()

      await wrapper.get('.ab-dropdown__selected').trigger('click')
      await search(wrapper, 'no matching supplier')

      expect(visibleOptionNames(wrapper)).toEqual([])
      expect(wrapper.get('.select__items').element.style.display).toBe('none')
      expect(wrapper.get('.select__items--empty').text()).toBe('dropdown.empty')

      await search(wrapper, '')

      expect(wrapper.find('.select__items--empty').exists()).toBe(false)
      expect(visibleOptionNames(wrapper)).toEqual(
        options.map(({ name }) => name)
      )
    })

    test('clears the query when closed and reopened', async () => {
      const wrapper = await mountSearchableChoice()

      await wrapper.get('.ab-dropdown__selected').trigger('click')
      await search(wrapper, 'beta')
      await wrapper.get('.ab-dropdown').trigger('focusout', {
        relatedTarget: document.createElement('button'),
      })

      expect(wrapper.get('.ab-dropdown__items').classes()).toContain('hidden')

      await wrapper.get('.ab-dropdown__selected').trigger('click')

      expect(wrapper.get('.select__search-input').element.value).toBe('')
      expect(visibleOptionNames(wrapper)).toEqual(
        options.map(({ name }) => name)
      )
      expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
        'Alpha Supplier'
      )
    })

    test.each(['manual', 'formulas'])(
      'retains multiple %s selections across searches and reopening',
      async (optionType) => {
        const wrapper = await mountSearchableChoice({
          multiple: true,
          option_type: optionType,
          default_value: { formula: 'split("value-1|value-3", "|")' },
          formula_name: {
            formula: 'split("Alpha Supplier|Beta Supplier|Gamma Partner", "|")',
          },
          formula_value: { formula: 'split("value-1|value-2|value-3", "|")' },
        })
        const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

        await wrapper.get('.ab-dropdown__selected').trigger('click')
        await search(wrapper, 'BETA')

        expect(visibleOptionNames(wrapper)).toEqual(['Beta Supplier'])
        expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
          'Alpha Supplier, Gamma Partner'
        )
        expect(dropdown.emitted('update:modelValue')).toBeUndefined()

        await wrapper
          .get('.ab-dropdownitem__item:not(.hidden) a')
          .trigger('click')

        expect(dropdown.emitted('update:modelValue')).toEqual([
          [['value-1', 'value-3', 'value-2']],
        ])
        expect(wrapper.get('.ab-dropdown__items').classes()).not.toContain(
          'hidden'
        )

        await search(wrapper, 'ALPHA')

        expect(visibleOptionNames(wrapper)).toEqual(['Alpha Supplier'])
        expect(
          wrapper.get('.ab-dropdownitem__item:not(.hidden)').classes()
        ).toContain('active')

        await wrapper.get('.ab-dropdown').trigger('focusout', {
          relatedTarget: document.createElement('button'),
        })
        await wrapper.get('.ab-dropdown__selected').trigger('click')

        expect(wrapper.get('.select__search-input').element.value).toBe('')
        expect(wrapper.findAll('.ab-dropdownitem__item.active')).toHaveLength(3)
        expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
          'Alpha Supplier, Beta Supplier, Gamma Partner'
        )
      }
    )

    test('selects a filtered option with the keyboard and closes on Escape', async () => {
      const wrapper = await mountSearchableChoice()
      const body = new DOMWrapper(document.body)
      const dropdown = wrapper.findComponent({ name: 'ABDropdown' })

      await wrapper.get('.ab-dropdown').trigger('focusin')
      await search(wrapper, 'beta')
      await body.trigger('keydown', { key: 'ArrowDown' })

      expect(
        wrapper.get('.ab-dropdownitem__item:not(.hidden)').classes()
      ).toContain('hover')

      await body.trigger('keydown', { key: 'Enter' })

      expect(dropdown.emitted('update:modelValue')).toEqual([['value-2']])
      expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
        'Beta Supplier'
      )
      expect(wrapper.get('.ab-dropdown__items').classes()).toContain('hidden')

      await wrapper.get('.ab-dropdown__selected').trigger('click')
      await search(wrapper, 'gamma')
      await body.trigger('keydown', { key: 'Escape' })

      expect(wrapper.get('.ab-dropdown__items').classes()).toContain('hidden')
      expect(wrapper.get('.select__search-input').element.value).toBe('')
      expect(wrapper.get('.ab-dropdown__selected-text').text()).toBe(
        'Beta Supplier'
      )
      expect(dropdown.emitted('update:modelValue')).toHaveLength(1)
    })
  })
})
