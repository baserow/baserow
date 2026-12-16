import sample from 'lodash/sample'
import sampleSize from 'lodash/sampleSize'

export function pickSuggestionTable(applications, selectedId, canUseTable) {
  const tables = applications
    .filter((app) => app.type === 'database' && !app.trashed)
    .flatMap((app) => app.tables || [])
    .filter((table) => !table.trashed && canUseTable(table))
  return tables.find((table) => table.id === selectedId) || sample(tables)
}

export function applicationSuggestions(kind, table, fields, filterTypes, t) {
  const candidates = fields.filter((field) => {
    if (field.trashed) return false
    if (['single_select', 'multiple_select'].includes(field.type)) {
      return field.select_options?.some(({ value }) => value?.trim())
    }
    return ['boolean', 'date', 'text'].includes(field.type)
  })
  const [condition] = filterSuggestions(candidates, [], filterTypes, t)
  const group =
    kind === 'dashboard' &&
    sample(candidates.filter((field) => field.type === 'single_select'))
  const examples = []
  if (condition) {
    examples.push(
      t(`fieldSuggestions.${kind}Condition`, { table: table.name, condition })
    )
  }
  if (group) {
    examples.push(
      t('fieldSuggestions.dashboardGroup', {
        table: table.name,
        field: group.name,
      })
    )
  } else {
    examples.push(t(`fieldSuggestions.${kind}Table`, { table: table.name }))
  }
  return examples
}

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

export function viewSuggestions(
  table,
  fields,
  viewTypes,
  workspaceId,
  filterTypes,
  t
) {
  const available = (type) =>
    viewTypes[type] &&
    !viewTypes[type].isDeactivated(workspaceId) &&
    viewTypes[type].isCompatibleWithDataSync(table.data_sync)
  const examples = []
  const visible = fields.filter((field) => !field.trashed)
  for (const [view, fieldType] of [
    ['kanban', 'single_select'],
    ['calendar', 'date'],
    ['gallery', 'file'],
  ]) {
    const field = sample(visible.filter((field) => field.type === fieldType))
    if (field && available(view))
      examples.push(t('fieldSuggestions.' + view, { field: field.name }))
  }
  if (available('form'))
    examples.push(t('fieldSuggestions.form', { table: table.name }))
  if (available('grid')) {
    const condition = sample(
      viewConditionSuggestions(visible, [], filterTypes, t)
    )
    examples.push(
      condition
        ? t('fieldSuggestions.filteredGrid', { condition })
        : t('fieldSuggestions.grid', { table: table.name })
    )
  }
  return sampleSize(examples, 3)
}
