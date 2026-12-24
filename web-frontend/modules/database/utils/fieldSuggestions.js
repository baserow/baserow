import range from 'lodash/range'
import sample from 'lodash/sample'
import sampleSize from 'lodash/sampleSize'
import sortBy from 'lodash/sortBy'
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

/** Remembers each random choice, so suggestions don't change while they are shown. */
export function createSampler() {
  const picked = new Map()
  return (key, choices) => {
    if (!choices.includes(picked.get(key))) picked.set(key, sample(choices))
    return picked.get(key)
  }
}

const RANKS = range(1000)
const relativeDates = {
  thisWeek: 'this_week',
  thisMonth: 'this_month',
  today: 'today',
}

function filterSuggestions(fields, filters, filterTypes, t, pick) {
  const used = new Set(filters.map(({ field }) => field))
  const examples = []
  const fallback = []
  for (const field of fields) {
    if (field.trashed || used.has(field.id)) continue
    const choices = []
    const pickFor = (name, values) => pick(field.id + ':' + name, values)
    const pickChoice = () => {
      const type = pickFor(
        'operator',
        choices.map(({ values }) => values.type)
      )
      return choices.find(({ values }) => values.type === type)
    }
    const add = (operator, key, value = '', display = value) => {
      const type = filterTypes[operator]
      if (type && !type.isDeprecated() && type.fieldIsCompatible(field)) {
        if (operator === 'date_is') {
          value = prepareMultiStepDateValue(
            '',
            type.getDefaultTimezone(field),
            relativeDates[key]
          )
        }
        choices.push({
          label: t('fieldSuggestions.' + key, {
            field: field.name,
            ...(display !== '' ? { value: display } : {}),
          }),
          field,
          values: { field: field.id, type: operator, value: String(value) },
        })
      }
    }
    const options = field.select_options?.filter(({ value }) => value?.trim())
    const optionId = pickFor(
      'option',
      (options || []).map(({ id }) => id)
    )
    const option = options?.find(({ id }) => id === optionId)
    if (option) {
      add('single_select_equal', 'isOption', option.id, option.value)
      add('multiple_select_has', 'hasOption', option.id, option.value)
    }
    if (field.type === 'text' && field.text_default?.trim()) {
      add('equal', 'isOption', field.text_default)
    }
    add('date_is', pickFor('date', Object.keys(relativeDates)))
    const checked = pickFor('checked', [true, false])
    add('boolean', checked ? 'checked' : 'unchecked', checked, '')
    add('higher_than', 'over', pickFor('over', [0, 10, 100]))
    if (choices.length) {
      examples.push(pickChoice())
    } else {
      add('not_empty', 'notEmpty')
      add('empty', 'empty')
      if (choices.length) fallback.push(pickChoice())
    }
  }
  const shuffled = (items) =>
    sortBy(items, ({ field }) => pick(field.id + ':rank', RANKS))
  return [...shuffled(examples), ...shuffled(fallback)].slice(0, 3)
}

export function viewConditionSuggestions(
  fields,
  filters,
  filterTypes,
  t,
  pick
) {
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
  return filterSuggestions(supported, filters, filterTypes, t, pick)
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
