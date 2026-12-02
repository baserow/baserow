import { nextTick } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import TextFilterWidget from '@baserow/modules/dashboard/components/widget/TextFilterWidget'

let wrapper, testApp
const widget = {
  id: 1,
  type: 'text_filter',
  title: 'Search',
  placeholder: 'Type here',
  default_value: 'Initial',
}
beforeEach(() => {
  testApp = new TestApp()
})
afterEach(() => {
  testApp.afterEach()
  vi.restoreAllMocks()
})

describe('TextFilterWidget', () => {
  test.each([
    { mode: 'raw', formula: 'table_context.1.field_10' },
    { mode: 'simple', formula: "get('table_context.1.field_10')" },
    { mode: 'advanced', formula: "get('table_context.1.field_10')" },
  ])(
    'resolves option objects from $mode references and follows metadata changes',
    async (options) => {
      const dropdown = {
        ...widget,
        mode: 'dropdown',
        options,
        default_value: '',
      }
      const store = testApp.store
      const source = {
        id: 1,
        table_id: 1,
        context_data: {
          field_10: [
            { id: 10, value: 'France', color: 'blue' },
            { id: 11, value: 'Belgium', color: 'red' },
          ],
        },
      }
      store.commit('dashboardApplication/SET_DATA_SOURCES', [source])
      store.commit('dashboardApplication/SET_WIDGETS', [dropdown])
      wrapper = await testApp.mount(TextFilterWidget, {
        props: { widget: dropdown },
      })
      await flushPromises()
      expect(
        wrapper.findAll('.select__item-name-text').map((item) => item.text())
      ).toEqual(['France', 'Belgium'])
      store.commit('dashboardApplication/SET_DATA_SOURCES', [
        {
          ...source,
          context_data: { field_10: [{ id: 12, value: 'Germany' }] },
        },
      ])
      await flushPromises()
      expect(
        wrapper.findAll('.select__item-name-text').map((item) => item.text())
      ).toEqual(['Germany'])
    }
  )
  test('rejects option objects without a label', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      options: { mode: 'raw', formula: 'table_context.1.field_10' },
    }
    testApp.store.commit('dashboardApplication/SET_DATA_SOURCES', [
      { id: 1, table_id: 1, context_data: { field_10: [{ id: 10 }] } },
    ])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('textFilterWidget.optionsError')
  })
  test('initializes multiple defaults after loading and keeps an explicit clear empty', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      multiple: true,
      options: { formula: 'France, Belgium', mode: 'raw' },
      default_value: ['France', 'Belgium'],
    }
    const store = testApp.store
    vi.spyOn(store.$client, 'get').mockResolvedValue({
      data: { results: ['France', 'Belgium'] },
    })
    await store.dispatch('dashboardApplication/forceSetWidgets', [dropdown])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toEqual([
      'France',
      'Belgium',
    ])
    expect(wrapper.get('.dropdown__selected-text').text()).toBe(
      'France, Belgium'
    )
    await wrapper.get('.select__footer button').trigger('click')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toEqual([])
    await store.dispatch('dashboardApplication/forceSetWidgets', [
      { ...dropdown, default_value: [...dropdown.default_value] },
    ])
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toEqual([])
    store.commit('dashboardApplication/RESET')
  })
  test('selects several values in place and clears to an empty list', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      multiple: true,
      options: { formula: 'France, Belgium', mode: 'raw' },
      default_value: '',
    }
    const store = testApp.store
    vi.spyOn(store.$client, 'get').mockResolvedValue({
      data: { results: ['France', 'Belgium'] },
    })
    await store.dispatch('dashboardApplication/forceSetWidgets', [dropdown])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    await wrapper.get('.dropdown__selected').trigger('click')
    for (const item of wrapper.findAll('.select__item-link'))
      await item.trigger('click')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toEqual([
      'France',
      'Belgium',
    ])
    expect(wrapper.get('.dropdown__selected-text').text()).toBe(
      'France, Belgium'
    )
    expect(wrapper.get('.dropdown__items').classes()).not.toContain('hidden')
    expect(
      wrapper.findAll('.select__item-name-text').map((item) => item.text())
    ).toEqual(['France', 'Belgium'])
    await wrapper.get('.select__footer button').trigger('click')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toEqual([])
    expect(wrapper.get('.dropdown__selected-placeholder').text()).toBe(
      'Type here'
    )
    store.commit('dashboardApplication/RESET')
  })
  test('resolves public dropdown choices from source context without a request', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      default_value: '',
      options: {
        formula: "get('table_context.9.field_10.*.value')",
        mode: 'advanced',
      },
    }
    const store = testApp.store
    const getOptions = vi.spyOn(store.$client, 'get').mockResolvedValue({
      data: { results: ['France'] },
    })
    store.commit('dashboardApplication/SET_DATA_SOURCES', [
      { id: 9, table_id: 9, context_data: { field_10: [{ value: 'France' }] } },
    ])
    await store.dispatch('dashboardApplication/forceSetWidgets', [dropdown])
    store.commit('dashboardApplication/SET_PUBLIC', {
      slug: 'shared',
      authToken: 'token',
    })
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    expect(wrapper.get('.select__item-name-text').text()).toBe('France')
    store.commit('dashboardApplication/UPDATE_DATA_SOURCE', {
      dataSourceId: 9,
      values: { context_data: { field_10: [{ value: 'Belgium' }] } },
    })
    await flushPromises()
    expect(wrapper.get('.select__item-name-text').text()).toBe('Belgium')
    store.commit('dashboardApplication/UPDATE_DATA_SOURCE', {
      dataSourceId: 9,
      values: { context_data: { field_10: [] } },
    })
    await flushPromises()
    expect(wrapper.findAll('.select__item-name-text')).toHaveLength(0)
    expect(getOptions).not.toHaveBeenCalled()
    store.commit('dashboardApplication/RESET')
  })
  test('resolves template options from the template context only', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      default_value: '',
      options: {
        formula: "get('table_context.9.field_10.*.value')",
        mode: 'advanced',
      },
    }
    const store = testApp.store
    store.commit('dashboardApplication/SET_DATA_SOURCES', [
      {
        id: 9,
        table_id: -1,
        context_table_id: 9,
        context_data: { field_10: [{ value: 'Private' }] },
      },
    ])
    store.commit('template/dashboardApplication/SET_DATA_SOURCES', [
      {
        id: 9,
        table_id: 9,
        context_data: { field_10: [{ value: 'Template' }] },
      },
    ])
    await store.dispatch('template/dashboardApplication/forceSetWidgets', [
      dropdown,
    ])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown, storePrefix: 'template/' },
    })
    await flushPromises()
    expect(wrapper.get('.select__item-name-text').text()).toBe('Template')
  })
  test('keeps selected values when the options formula fails', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      options: {
        formula: "get('table_context.999.field_10.*.value')",
        mode: 'advanced',
      },
    }
    const store = testApp.store
    await store.dispatch('dashboardApplication/forceSetWidgets', [dropdown])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('textFilterWidget.optionsError')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      'Initial'
    )
  })
  test('selects and clears dropdown values without changing option order or losing input text', async () => {
    const dropdown = {
      ...widget,
      mode: 'dropdown',
      options: { formula: 'France, Belgium, Morocco', mode: 'raw' },
      default_value: '',
    }
    const store = testApp.store
    const getOptions = vi.spyOn(store.$client, 'get').mockResolvedValue({
      data: { results: ['France', 'Belgium', 'Morocco'] },
    })
    await store.dispatch('dashboardApplication/forceSetWidgets', [dropdown])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: dropdown },
    })
    await flushPromises()
    const names = () =>
      wrapper.findAll('.select__item-name-text').map((item) => item.text())
    expect(names()).toEqual(['France', 'Belgium', 'Morocco'])
    await wrapper.get('.dropdown__selected').trigger('click')
    await wrapper.findAll('.select__item-link')[1].trigger('click')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      'Belgium'
    )
    expect(wrapper.get('.dropdown__selected-text').text()).toBe('Belgium')
    expect(names()).toEqual(['France', 'Belgium', 'Morocco'])
    await wrapper.get('.dropdown__selected').trigger('click')
    await wrapper.get('.select__search-input').setValue('Fra')
    await wrapper.get('.select__search-input').trigger('keyup')
    expect(wrapper.findAll('.select__item.visible')).toHaveLength(1)
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      'Belgium'
    )
    await wrapper.get('.select__footer button').trigger('click')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe('')
    await wrapper.setProps({ widget: { ...dropdown, mode: 'input' } })
    await wrapper.get('input').setValue('Unlisted value')
    await wrapper.setProps({ widget: dropdown })
    expect(wrapper.get('.dropdown__selected-text').text()).toBe(
      'Unlisted value'
    )
    expect(getOptions).not.toHaveBeenCalled()
    store.commit('dashboardApplication/RESET')
  })
  test('renders an accessible input and preserves viewer values across unrelated changes', async () => {
    const store = testApp.store
    await store.dispatch('dashboardApplication/forceSetWidgets', [
      { ...widget },
    ])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: { ...widget } },
    })
    expect(wrapper.html()).toMatchSnapshot()
    const input = wrapper.get('input')
    expect(input.element.value).toBe('Initial')
    await input.setValue('Viewer text')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      'Viewer text'
    )
    await store.dispatch('dashboardApplication/forceUpdateWidget', {
      widgetId: 1,
      values: { title: 'Renamed' },
    })
    await wrapper.setProps({ widget: { ...widget, title: 'Renamed' } })
    expect(input.element.value).toBe('Viewer text')
    await input.setValue('')
    expect(input.element.value).toBe('')
    await store.dispatch('dashboardApplication/forceUpdateWidget', {
      widgetId: 1,
      values: { default_value: 'New default' },
    })
    await nextTick()
    expect(input.element.value).toBe('New default')
    store.commit('dashboardApplication/RESET')
  })
})

describe('TextFilterWidget input', () => {
  test('applies numbers live and distinguishes incomplete drafts from invalid input', async () => {
    const config = { ...widget, input_format: 'number', default_value: '0' }
    const store = testApp.store
    await store.dispatch('dashboardApplication/forceSetWidgets', [config])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: config },
    })
    const input = wrapper.get('input')
    const field = wrapper.get('.dashboard-text-filter-widget__input')
    const errorHint =
      '.control__label .dashboard-text-filter-widget__input-error'
    expect(input.element.value).toBe('0')

    await input.setValue('-12345678901234567890,05')
    expect(input.element.value).toBe('-12345678901234567890,05')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      '-12345678901234567890.05'
    )

    for (const [draft, showErrorWhileTyping] of [
      ['abc', true],
      ['-', false],
      ['12,', false],
      ['+.', false],
    ]) {
      await input.setValue(draft)
      expect(field.classes('form-input--error')).toBe(showErrorWhileTyping)
      expect(wrapper.find(errorHint).exists()).toBe(showErrorWhileTyping)
      expect(input.attributes('aria-invalid')).toBe(
        showErrorWhileTyping ? 'true' : undefined
      )
      expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
        '-12345678901234567890.05'
      )
      await input.trigger('blur')
      expect(field.classes('form-input--error')).toBe(true)
      expect(input.attributes('aria-invalid')).toBe('true')
      const descriptionId = input.attributes('aria-describedby')
      const hint = wrapper.get(errorHint)
      expect(hint.attributes('tabindex')).toBe('0')
      expect(hint.attributes('aria-describedby')).toBe(descriptionId)
      expect(wrapper.get(`#${descriptionId}`).text()).toBe(
        'textFilterWidget.invalidNumber'
      )
      expect(wrapper.find('.control__messages').exists()).toBe(false)
      expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
        '-12345678901234567890.05'
      )
    }

    await input.setValue('12,25')
    expect(field.classes('form-input--error')).toBe(false)
    expect(input.attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.find(errorHint).exists()).toBe(false)
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe(
      '12.25'
    )

    await input.setValue('')
    expect(store.getters['dashboardApplication/getWidgetValues'][1]).toBe('')
    store.commit('dashboardApplication/RESET')
  })

  test('an input without its own placeholder gets a default one', async () => {
    const input = { ...widget, mode: 'input', placeholder: '' }
    await testApp.store.dispatch('dashboardApplication/forceSetWidgets', [
      input,
    ])
    wrapper = await testApp.mount(TextFilterWidget, {
      props: { widget: input },
    })

    expect(wrapper.get('input').attributes('placeholder')).toBe(
      'textFilterWidget.inputDefaultPlaceholder'
    )
    testApp.store.commit('dashboardApplication/RESET')
  })
})

const condition = { id: 'c', field: 5, type: 'contains', value: '' }
const emptyGroup = { filter_type: 'AND', filters: [], filter_groups: [] }
test.each([
  ['no link', [], true],
  ['a link without conditions', [{ group: emptyGroup }], true],
  [
    'a disabled link',
    [{ enabled: false, group: { ...emptyGroup, filters: [condition] } }],
    true,
  ],
  [
    'a link with a condition',
    [{ group: { ...emptyGroup, filters: [condition] } }],
    false,
  ],
  [
    'a link with only an alternative',
    [
      {
        group: emptyGroup,
        empty_behavior: 'apply_alternative',
        alternative_group: { ...emptyGroup, filters: [condition] },
      },
    ],
    false,
  ],
])('editors see "Not applied" with %s', async (_, links, notApplied) => {
  const filter = {
    ...widget,
    mode: 'input',
    target_filters: links.map((link) => ({
      target_widget_id: 9,
      enabled: true,
      empty_behavior: 'apply_nothing',
      ...link,
    })),
  }
  const store = testApp.store
  await store.dispatch('dashboardApplication/forceSetWidgets', [filter])
  await store.dispatch('dashboardApplication/enterEditMode')
  wrapper = await testApp.mount(TextFilterWidget, { props: { widget: filter } })

  expect(wrapper.text().includes('textFilterWidget.notApplied')).toBe(
    notApplied
  )
  store.commit('dashboardApplication/RESET')
})
