import sample from 'lodash/sample'
import sampleSize from 'lodash/sampleSize'

export function filterSuggestions(
  fields,
  filters,
  filterTypes,
  t,
  { hasUserSource = false, pageParameters = [], clarification = [] } = {}
) {
  const used = new Set(filters.map(({ field }) => field))
  const examples = []
  const fallback = []
  for (const field of fields) {
    if (
      field.trashed ||
      (clarification.length
        ? !clarification.includes(field.id)
        : used.has(field.id))
    )
      continue
    const choices = []
    const add = (operator, key, values = {}) => {
      const type = filterTypes[operator]
      if (type && !type.isDeprecated() && type.fieldIsCompatible(field)) {
        choices.push(
          t('fieldSuggestions.' + key, { field: field.name, ...values })
        )
      }
    }
    const options = field.select_options?.filter(({ value }) => value?.trim())
    for (const option of sampleSize(options, clarification.length ? 3 : 1)) {
      add('single_select_equal', 'isOption', { value: option.value })
      add('multiple_select_has', 'hasOption', { value: option.value })
    }
    if (field.type === 'text' && field.text_default?.trim()) {
      add('equal', 'isOption', { value: field.text_default })
    }
    add('date_is', sample(['thisWeek', 'thisMonth', 'today']))
    add('boolean', sample(['checked', 'unchecked']))
    add('has_file_type', sample(['hasImage', 'hasDocument']))
    if (field.type === 'rating') {
      add('higher_than_or_equal', 'atLeast', {
        value: Math.max(1, field.max_value - 1),
      })
    } else {
      add('higher_than', 'over', { value: sample([0, 10, 100]) })
    }
    if (hasUserSource && field.type === 'email') add('equal', 'myEmail')
    const parameter = sample(
      pageParameters.filter(
        ({ type }) =>
          (type === 'numeric' && field.type === 'number') ||
          (type === 'text' && field.type === 'text')
      )
    )
    if (parameter) add('equal', 'parameter', { parameter: parameter.name })
    if (choices.length) {
      examples.push(...sampleSize(choices, clarification.length === 1 ? 3 : 1))
    } else {
      add('not_empty', 'notEmpty')
      add('empty', 'empty')
      if (choices.length) fallback.push(sample(choices))
    }
  }
  return [...sampleSize(examples, 3), ...sampleSize(fallback, 3)].slice(0, 3)
}
