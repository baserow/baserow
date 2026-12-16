import sample from 'lodash/sample'
import sampleSize from 'lodash/sampleSize'

function filterSuggestions(fields, filters, filterTypes, t) {
  const used = new Set(filters.map(({ field }) => field))
  const examples = []
  const fallback = []
  for (const field of fields) {
    if (field.trashed || used.has(field.id)) continue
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
    for (const option of sampleSize(options, 1)) {
      add('single_select_equal', 'isOption', { value: option.value })
      add('multiple_select_has', 'hasOption', { value: option.value })
    }
    if (field.type === 'text' && field.text_default?.trim()) {
      add('equal', 'isOption', { value: field.text_default })
    }
    add('date_is', sample(['thisWeek', 'thisMonth', 'today']))
    add('boolean', sample(['checked', 'unchecked']))
    add('higher_than', 'over', { value: sample([0, 10, 100]) })
    if (choices.length) {
      examples.push(sample(choices))
    } else {
      add('not_empty', 'notEmpty')
      add('empty', 'empty')
      if (choices.length) fallback.push(sample(choices))
    }
  }
  return [...sampleSize(examples, 3), ...sampleSize(fallback, 3)].slice(0, 3)
}

export function viewConditionSuggestions(fields, filters, filterTypes, t) {
  // The scoped view action accepts fewer field types than the manual filter editor.
  const supported = fields.filter((field) => {
    if (['single_select', 'multiple_select'].includes(field.type)) {
      return field.select_options?.some(({ value }) => value?.trim())
    }
    if (field.type === 'formula') {
      return ['text', 'char', 'url', 'number', 'boolean', 'date'].includes(
        field.formula_type
      )
    }
    return ['text', 'number', 'boolean', 'date'].includes(field.type)
  })
  return filterSuggestions(supported, filters, filterTypes, t)
}

export function viewOrderingSuggestions(
  fields,
  rules,
  t,
  { grouping, atLimit, canCreateField }
) {
  const examples = []
  for (const field of fields.filter((field) => !field.trashed)) {
    const rule = rules.find((rule) => rule.field === field.id)
    if (rule) {
      examples.push(
        t(
          grouping
            ? 'fieldSuggestions.reverseGroup'
            : 'fieldSuggestions.reverseSort',
          { field: field.name }
        )
      )
    } else if (!atLimit) {
      const type = field.formula_type || field.type
      const isDate = ['date', 'created_on', 'last_modified'].includes(type)
      let key = 'sortAscending'
      if (grouping) key = 'groupField'
      else if (isDate) key = 'sortNewest'
      else if (['number', 'rating'].includes(type)) key = 'sortHighest'
      examples.push(t('fieldSuggestions.' + key, { field: field.name }))
      if (grouping && isDate && canCreateField)
        examples.push(t('fieldSuggestions.groupMonth', { field: field.name }))
    }
  }
  return sampleSize(examples, 3)
}
