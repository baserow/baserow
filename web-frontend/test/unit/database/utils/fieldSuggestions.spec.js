import { describe, expect, test } from 'vitest'
import {
  applicationSuggestions,
  canSwitchFilterOperator,
  filterSuggestions,
  pickSuggestionTable,
  viewSuggestions,
  viewConditionSuggestions,
  viewOrderingSuggestions,
} from '@baserow/modules/database/utils/fieldSuggestions'

const t = (key, values) => [key, ...Object.values(values || {})].join(' ')
const types = Object.fromEntries(
  Object.entries({
    single_select_equal: 'single_select',
    higher_than: 'number',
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

describe('application suggestions', () => {
  const table = { id: 1, name: 'Projects' }

  test('prefers the selected table only among accessible workspace tables', () => {
    const other = { id: 2, name: 'Tasks' }
    const apps = [
      { type: 'database', tables: [table, other, { id: 3, trashed: true }] },
      { type: 'database', trashed: true, tables: [{ id: 4 }] },
    ]
    expect(pickSuggestionTable(apps, 2, () => true)).toBe(other)
    for (const id of [2, 3, 4, 5]) {
      expect(pickSuggestionTable(apps, id, (item) => item !== other)).toBe(
        table
      )
    }
    expect(pickSuggestionTable(apps, 1, () => false)).toBeUndefined()
  })

  test('uses a real choice and a categorical field for a dashboard', () => {
    const suggestions = applicationSuggestions(
      'dashboard',
      table,
      [fields[0], { ...fields[2], trashed: true }],
      types,
      t
    )
    expect(suggestions).toEqual([
      expect.stringMatching(
        /^fieldSuggestions.dashboardCondition Projects fieldSuggestions.isOption Stage (Shipped|Ready)$/
      ),
      'fieldSuggestions.dashboardGroup Projects Stage',
    ])
  })

  test('keeps a table example without guessing what numeric fields mean', () => {
    expect(
      applicationSuggestions(
        'agent',
        table,
        [
          { type: 'number', name: 'Customer ID' },
          { ...fields[0], select_options: [{ value: ' ' }] },
        ],
        types,
        t
      )
    ).toEqual(['fieldSuggestions.agentTable Projects'])
  })
})

describe('field suggestions', () => {
  test('uses available options, the rating scale and compatible operators', () => {
    const suggestions = filterSuggestions(fields, [], types, t)
    expect(suggestions).toHaveLength(3)
    expect(suggestions).toContain('fieldSuggestions.atLeast Score 2')
    expect(
      suggestions.some((text) => /isOption Stage (Shipped|Ready)$/.test(text))
    ).toBe(true)
    expect(
      suggestions.some((text) =>
        /fieldSuggestions\.(thisWeek|thisMonth|today) Deadline/.test(text)
      )
    ).toBe(true)
    expect(
      filterSuggestions(
        fields,
        fields.map((f) => ({ field: f.id })),
        types,
        t
      )
    ).toEqual([])
  })

  test('uses only page parameters supplied by the editor', () => {
    const context = { pageParameters: [{ name: 'project', type: 'text' }] }
    const available = fields.slice(-1)
    expect(filterSuggestions(available, [], types, t, context)).toEqual([
      'fieldSuggestions.parameter Slug project',
    ])
    expect(filterSuggestions(available, [], types, t)).toEqual([])
  })

  test('offers actual values for the field needing clarification', () => {
    expect(
      filterSuggestions(fields, [], types, t, { clarification: [1] }).sort()
    ).toEqual([
      'fieldSuggestions.isOption Stage Ready',
      'fieldSuggestions.isOption Stage Shipped',
    ])
  })

  test('uses the configured text default as a filter example', () => {
    const slug = { ...fields[3], text_default: 'new-project' }
    expect(filterSuggestions([slug], [], types, t)).toEqual([
      'fieldSuggestions.isOption Slug new-project',
    ])
  })
})

test('view and color suggestions pair the displayed option with its ID', () => {
  const candidates = [...fields, { id: 6, type: 'file', name: 'Photos' }]
  const suggestions = viewConditionSuggestions(
    candidates,
    [{ field: 3 }],
    types,
    t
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
  const [date] = viewConditionSuggestions([fields[2]], [], types, t)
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
    t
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

test('sorts numbers and dates descending and text ascending', () => {
  const sorts = viewOrderingSuggestions(fields.slice(1), [], t, {
    grouping: false,
  })
  expect(sorts).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        label: 'fieldSuggestions.sortHighest Score',
        order: 'DESC',
      }),
      expect.objectContaining({
        label: 'fieldSuggestions.sortNewest Deadline',
        order: 'DESC',
      }),
      expect.objectContaining({
        label: 'fieldSuggestions.sortAscending Slug',
        order: 'ASC',
      }),
    ])
  )
})

test('reverses an existing group at the limit and leaves formula creation to Kuma', () => {
  const rule = { field: 2, order: 'ASC' }
  const options = {
    grouping: true,
    canCreateField: true,
    canUpdate: () => true,
  }
  const scoped = fields.slice(1, 3)
  const reverse = {
    label: 'fieldSuggestions.reverseGroup Score',
    field: fields[1],
    rule,
    order: 'DESC',
  }
  const examples = viewOrderingSuggestions(scoped, [rule], t, options)
  expect(examples).toEqual(
    expect.arrayContaining([
      reverse,
      expect.objectContaining({
        label: 'fieldSuggestions.groupField Deadline',
        order: 'ASC',
      }),
      'fieldSuggestions.groupMonth Deadline',
    ])
  )
  expect(
    viewOrderingSuggestions(scoped, [rule], t, { ...options, atLimit: true })
  ).toEqual([reverse])
  expect(
    viewOrderingSuggestions(scoped, [rule], t, {
      ...options,
      atLimit: true,
      canUpdate: () => false,
    })
  ).toEqual([])
})

test('suggests available view types only when their required fields exist', () => {
  const available = {
    isDeactivated: () => false,
    isCompatibleWithDataSync: () => true,
  }
  const viewTypes = {
    kanban: available,
    gallery: available,
    calendar: { ...available, isDeactivated: () => true },
    form: { ...available, isCompatibleWithDataSync: () => false },
  }
  expect(
    viewSuggestions({ name: 'Projects' }, fields, viewTypes, 3, types, t)
  ).toEqual(['fieldSuggestions.kanban Stage'])
  expect(
    viewSuggestions(
      { name: 'Projects' },
      [fields[0]],
      { grid: available },
      3,
      types,
      t
    )
  ).toEqual([
    expect.stringMatching(
      /^fieldSuggestions.filteredGrid fieldSuggestions.isOption Stage (Shipped|Ready)$/
    ),
  ])
})
