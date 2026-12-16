import { describe, expect, test } from 'vitest'
import {
  applicationSuggestions,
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
    date_is: 'date',
    equal: 'text',
  }).map(([name, type]) => [
    name,
    {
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
    select_options: [{ value: 'Shipped' }, { value: 'Ready' }],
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

test('view and color conditions use compatible action inputs and real select options', () => {
  const candidates = [...fields, { id: 6, type: 'file', name: 'Photos' }]
  expect(
    viewConditionSuggestions(candidates, [{ field: 3 }], types, t)
  ).toEqual([
    expect.stringMatching(/^fieldSuggestions.isOption Stage (Shipped|Ready)$/),
  ])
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
})
