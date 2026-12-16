import { expect, test } from 'vitest'
import { viewConditionSuggestions } from '@baserow/modules/database/utils/fieldSuggestions'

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

test('view and color conditions use compatible action inputs and real select options', () => {
  const candidates = [...fields, { id: 6, type: 'file', name: 'Photos' }]
  expect(
    viewConditionSuggestions(candidates, [{ field: 3 }], types, t)
  ).toEqual([
    expect.stringMatching(/^fieldSuggestions.isOption Stage (Shipped|Ready)$/),
  ])
})
