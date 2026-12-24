import { flushPromises } from '@vue/test-utils'
import ViewFieldConditionsForm from '@baserow/modules/database/components/view/ViewFieldConditionsForm'
import { TestApp } from '@baserow/test/helpers/testApp'

let testApp
beforeEach(() => {
  testApp = new TestApp()
})
afterEach(() => testApp.afterEach())

test.each([
  ['editable', {}],
  ['database read permissions', { readOnly: true }],
  ['disabled', { disableFilter: true }],
  ['read-only filters', { filterReadOnly: true }],
])('%s applies to root and nested filter controls', async (name, props) => {
  const wrapper = await testApp.mount(ViewFieldConditionsForm, {
    props: {
      fields: [{ id: 1, name: 'Name', type: 'text', primary: true }],
      filters: [
        { id: 1, field: 1, type: 'equal', value: 'Root', group: null },
        { id: 2, field: 1, type: 'equal', value: 'Outer', group: 'outer' },
        { id: 3, field: 1, type: 'equal', value: 'Inner', group: 'inner' },
        { id: 4, field: 1, type: 'equal', value: 'Second', group: 'inner' },
        { id: 5, field: 999, type: 'equal', value: 'Missing', group: 'inner' },
      ],
      filterGroups: [
        { id: 'outer', filter_type: 'AND', parent_group: null },
        { id: 'inner', filter_type: 'OR', parent_group: 'outer' },
      ],
      filterType: 'AND',
      disableFilter: false,
      readOnly: false,
      ...props,
    },
  })

  expect({
    deleteButtons: wrapper.findAll('.filters__remove').length,
    addButtons: wrapper.findAll('.filters__group-item-actions').length,
    dropdowns: wrapper
      .findAll('.dropdown')
      .map((dropdown) => dropdown.classes().includes('dropdown--disabled')),
    values: wrapper.findAll('.filters__value input').map((input) => ({
      value: input.element.value,
      disabled: input.element.disabled,
    })),
    misconfigured: wrapper.find('.filters__misconfigured-text').text(),
  }).toMatchSnapshot()
})

test('names each value by its field and current condition', async () => {
  const filters = [
    { id: 1, field: 1, type: 'equal', value: 'Jane', group: null },
    { id: 2, field: 2, type: 'equal', value: 'Lyon', group: null },
  ]
  const wrapper = await testApp.mount(ViewFieldConditionsForm, {
    props: {
      fields: [
        { id: 1, name: 'Name', type: 'text', primary: true },
        { id: 2, name: 'City', type: 'text' },
      ],
      filters,
      filterGroups: [],
      filterType: 'AND',
      disableFilter: false,
      readOnly: false,
    },
  })
  const names = () =>
    wrapper
      .findAll('.filters__value input')
      .map((input) => input.attributes('aria-label'))
  expect(names()).toEqual(['Name viewFilter.is', 'City viewFilter.is'])
  await wrapper.setProps({
    filters: [filters[0], { ...filters[1], type: 'contains' }],
  })
  expect(names()).toEqual(['Name viewFilter.is', 'City viewFilter.contains'])
})

const mountFilter = (field, type) =>
  testApp.mount(ViewFieldConditionsForm, {
    props: {
      fields: [{ id: 1, ...field }],
      filters: [{ id: 1, field: 1, type, value: '', group: null }],
      filterGroups: [],
      filterType: 'AND',
      disableFilter: false,
      readOnly: false,
    },
  })

test.each([
  ['single_select', 'single_select_equal', 'viewFilter.is'],
  ['multiple_select', 'multiple_select_has', 'viewFilter.hasAnyOf'],
  ['multiple_collaborators', 'multiple_collaborators_has', 'viewFilter.has'],
])(
  'names the focused %s filter search by field and condition',
  async (type, condition, label) => {
    const wrapper = await mountFilter(
      { type, name: 'Team', select_options: [] },
      condition
    )
    const dropdown = wrapper.get('.filters__value .dropdown')
    dropdown.element.focus()
    await flushPromises()
    const search = dropdown.get('input')
    expect(document.activeElement).toBe(search.element)
    expect(search.attributes('aria-label')).toBe(`Team ${label}`)
  }
)

test('the deprecated date migration action retains its visible name', async () => {
  const wrapper = await mountFilter({ type: 'date', name: 'Due' }, 'date_equal')
  const action = wrapper.get('.filters__value button')
  expect(action.text()).toBe(
    'ViewFilterTypeDateUpgradeToMultiStep.migrateButtonText'
  )
  expect(action.attributes('aria-label')).toBeUndefined()
  expect(action.attributes('type')).toBe('button')
})
