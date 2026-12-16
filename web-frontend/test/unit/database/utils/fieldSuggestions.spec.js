import { describe, expect, test } from 'vitest'
import {
  filterSuggestions,
  viewSuggestions,
  viewConditionSuggestions,
  viewOrderingSuggestions,
} from '@baserow/modules/database/utils/fieldSuggestions'

const t = (key, values) => [key, ...Object.values(values || {})].join(' ')
const types = Object.fromEntries(
  Object.entries({
    single_select_equal: 'single_select',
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
