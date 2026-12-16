import sample from 'lodash/sample'
import sampleSize from 'lodash/sampleSize'
import { prepareMultiStepDateValue } from '@baserow/modules/database/utils/date'
import { createNewUndoRedoActionGroupId } from '@baserow/modules/database/utils/action'
import { createFiltersTree } from '@baserow/modules/database/utils/view'

export function undoableViewSuggestion(label, summary, execute) {
  return {
    label,
    async apply() {
      const actionGroupId = createNewUndoRedoActionGroupId()
      const result = await execute(actionGroupId)
      return { summary, result, changed: true, actionGroupId }
    },
  }
}

export function canSwitchFilterOperator(view) {
  if (view.filters_disabled || view.filters.length < 2) return false
  const root = createFiltersTree(
    view.filter_type,
    view.filters,
    view.filter_groups
  )
  const groups = root.children.filter((group) => group.hasFilters())
  return root.filters.length + groups.length > 1
}

const relativeDates = {
  thisWeek: 'this_week',
  thisMonth: 'this_month',
  today: 'today',
}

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
  {
    asCondition = false,
    hasUserSource = false,
    pageParameters = [],
    clarification = [],
  } = {}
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
    const add = (operator, key, values = {}, value = values.value ?? '') => {
      const type = filterTypes[operator]
      if (type && !type.isDeprecated() && type.fieldIsCompatible(field)) {
        const label = t('fieldSuggestions.' + key, {
          field: field.name,
          ...values,
        })
        if (!asCondition) {
          choices.push(label)
          return
        }
        if (operator === 'date_is') {
          value = prepareMultiStepDateValue(
            '',
            type.getDefaultTimezone(field),
            relativeDates[key]
          )
        }
        choices.push({
          label,
          field,
          values: { field: field.id, type: operator, value: String(value) },
        })
      }
    }
    const options = field.select_options?.filter(({ value }) => value?.trim())
    for (const option of sampleSize(options, clarification.length ? 3 : 1)) {
      add('single_select_equal', 'isOption', { value: option.value }, option.id)
      add(
        'multiple_select_has',
        'hasOption',
        { value: option.value },
        option.id
      )
    }
    if (field.type === 'text' && field.text_default?.trim()) {
      add('equal', 'isOption', { value: field.text_default })
    }
    add('date_is', sample(Object.keys(relativeDates)))
    const checked = sample([true, false])
    add('boolean', checked ? 'checked' : 'unchecked', {}, checked)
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
  return filterSuggestions(supported, filters, filterTypes, t, {
    asCondition: true,
  })
}

export function viewOrderingSuggestions(
  fields,
  rules,
  t,
  { grouping, atLimit, canCreateField, canUpdate }
) {
  const examples = []
  for (const field of fields) {
    if (field.trashed) continue
    const rule = rules.find((rule) => rule.field === field.id)
    if (rule ? rule._?.loading || !canUpdate(rule) : atLimit) continue
    const type = field.formula_type || field.type
    const isDate = ['date', 'created_on', 'last_modified'].includes(type)
    const numeric = ['number', 'rating'].includes(type)
    let key = 'sortAscending'
    let order = 'ASC'
    if (rule) {
      key = grouping ? 'reverseGroup' : 'reverseSort'
      order = rule.order === 'ASC' ? 'DESC' : 'ASC'
    } else if (grouping) {
      key = 'groupField'
      if (isDate && canCreateField) {
        examples.push(t('fieldSuggestions.groupMonth', { field: field.name }))
      }
    } else if (isDate || numeric) {
      key = isDate ? 'sortNewest' : 'sortHighest'
      order = 'DESC'
    }
    const label = t('fieldSuggestions.' + key, { field: field.name })
    examples.push({ label, field, rule, order })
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
        ? t('fieldSuggestions.filteredGrid', { condition: condition.label })
        : t('fieldSuggestions.grid', { table: table.name })
    )
  }
  return sampleSize(examples, 3)
}
