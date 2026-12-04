import { expect, test } from 'vitest'
import { getFormulaPrompt } from '@baserow/modules/core/formula/prompt'

const translate = (key, values) => values?.name ?? key.split('.').at(-1)

test('suggests a unique field by name and keeps the full paths for generation', () => {
  const sources = ['Customers', 'Projects'].map((name) => ({
    name,
    type: 'object',
    nodes: [{ name: 'Status', type: 'string' }],
  }))
  sources[0].nodes.push({ name: 'Id', identifier: 'id', type: 'integer' })
  const hierarchy = [{ type: 'data', nodes: sources }]
  expect(getFormulaPrompt(hierarchy, false, translate).suggestions).toEqual([
    'greetingSuggestion',
  ])
  sources[1].nodes.push({
    name: 'Project title',
    identifier: 'title',
    type: 'string',
  })
  const { suggestions, references } = getFormulaPrompt(
    hierarchy,
    false,
    translate
  )
  expect(suggestions).toEqual(['Project title', 'greetingSuggestion'])
  expect(references).toContainEqual({
    path: 'Projects.title',
    name: 'Projects / Project title',
    type: 'string',
  })
})

test('offers compact mode-appropriate examples when a field name is too long to suggest', () => {
  const hierarchy = [
    {
      type: 'data',
      nodes: [
        {
          name: 'Record',
          nodes: [
            {
              name: 'The full name of the customer who placed the order',
              type: 'string',
            },
          ],
        },
      ],
    },
  ]
  expect(getFormulaPrompt(hierarchy, false, translate).suggestions).toEqual([
    'greetingSuggestion',
  ])
  const { suggestions } = getFormulaPrompt(hierarchy, true, translate)
  expect(['todaySuggestion', 'yearSuggestion']).toContain(suggestions[0])
  expect(suggestions[1]).toBe('greetingSuggestion')
})
