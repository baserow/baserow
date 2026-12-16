import { expect, test } from 'vitest'
import {
  canSwitchFilterOperator,
  createSampler,
  viewConditionSuggestions,
  viewOrderingSuggestions,
} from '@baserow/modules/database/utils/fieldSuggestions'

const t = (key, values) => [key, ...Object.values(values || {})].join(' ')
const types = Object.fromEntries(
  Object.entries({
    single_select_equal: 'single_select',
    higher_than_or_equal: 'rating',
    boolean: 'boolean',
    date_is: 'date',
    equal: 'text',
  }).map(([name, type]) => [
    name,
    {
      getDefaultTimezone: () => 'Europe/Rome',
      isDeprecated: () => false,
      fieldIsCompatible: (field) => field.type === type,
    },
  ])
)
const fields = [
  {
    id: 1,
    name: 'Stage',
    type: 'single_select',
    select_options: [
      { id: 8, value: 'Shipped' },
      { id: 9, value: 'Ready' },
    ],
  },
  { id: 2, name: 'Score', type: 'rating', max_value: 3 },
  { id: 3, name: 'Deadline', type: 'date' },
  { id: 4, name: 'Slug', type: 'text' },
]

test('view and color suggestions pair the displayed option with its ID', () => {
  const candidates = [...fields, { id: 6, type: 'file', name: 'Photos' }]
  const suggestions = viewConditionSuggestions(
    candidates,
    [{ field: 3 }],
    types,
    t,
    createSampler()
  )
  expect(suggestions).toHaveLength(1)
  const [{ label, values }] = suggestions
  const option = fields[0].select_options.find(
    (option) => String(option.id) === values.value
  )
  expect(values).toEqual({
    field: 1,
    type: 'single_select_equal',
    value: String(option.id),
  })
  expect(label).toBe('fieldSuggestions.isOption Stage ' + option.value)
})

test('relative dates and checkboxes use the displayed condition and field timezone', () => {
  const [date] = viewConditionSuggestions(
    [fields[2]],
    [],
    types,
    t,
    createSampler()
  )
  const operator = {
    thisWeek: 'this_week',
    thisMonth: 'this_month',
    today: 'today',
  }[date.label.split(' ')[0].split('.')[1]]
  expect(date.values.value).toBe('Europe/Rome??' + operator)
  const [flag] = viewConditionSuggestions(
    [{ id: 5, type: 'boolean', name: 'Active' }],
    [],
    types,
    t,
    createSampler()
  )
  expect(flag.values.value).toBe(
    String(flag.label === 'fieldSuggestions.checked Active')
  )
})

test('only offers an operator change between multiple active top-level conditions', () => {
  const view = {
    filters: [{ group: 1 }, { group: 2 }],
    filter_groups: [{ id: 1 }, { id: 2, parent_group: 1 }],
  }
  expect(canSwitchFilterOperator(view)).toBe(false)
  view.filters.push({ group: null })
  expect(canSwitchFilterOperator(view)).toBe(true)
  expect(canSwitchFilterOperator({ ...view, filters_disabled: true })).toBe(
    false
  )
})

test('suggestions stay the same while filters are edited', () => {
  const texts = [10, 11, 12, 13, 14].map((id) => ({
    id,
    type: 'text',
    name: 'Text ' + id,
    text_default: 'Default',
  }))
  const pick = createSampler()
  const labels = (filters) =>
    viewConditionSuggestions(
      [...texts, ...fields],
      filters,
      types,
      t,
      pick
    ).map(({ label }) => label)
  const [first, ...rest] = viewConditionSuggestions(
    [...texts, ...fields],
    [],
    types,
    t,
    pick
  )
  for (let i = 0; i < 20; i++) {
    expect(labels([])).toEqual([first, ...rest].map(({ label }) => label))
  }
  expect(labels([{ field: first.field.id }]).slice(0, 2)).toEqual(
    rest.map(({ label }) => label)
  )
})

test('offers type-aware sorts and groupings within the remaining levels', () => {
  const scoped = fields.slice(1, 3)
  expect(
    viewOrderingSuggestions(scoped, [], t, { grouping: false }).sort()
  ).toEqual([
    'fieldSuggestions.sortHighest Score',
    'fieldSuggestions.sortNewest Deadline',
  ])
  expect(
    viewOrderingSuggestions(scoped, [{ field: 2 }], t, {
      grouping: true,
      canCreateField: true,
    }).sort()
  ).toEqual([
    'fieldSuggestions.groupField Deadline',
    'fieldSuggestions.groupMonth Deadline',
    'fieldSuggestions.reverseGroup Score',
  ])
  expect(
    viewOrderingSuggestions(scoped, [{ field: 2 }], t, {
      grouping: true,
      atLimit: true,
    })
  ).toEqual(['fieldSuggestions.reverseGroup Score'])
})
