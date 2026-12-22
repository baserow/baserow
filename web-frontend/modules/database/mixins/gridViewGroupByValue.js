// Reference fields (selects, links, collaborators) supply display values.
// A null display is an empty group, not a request to render its raw ID.
export function getGroupRowValue(field, fieldType, path, display) {
  const key = `field_${field.id}`
  return display?.[key] !== undefined
    ? display[key]
    : fieldType.getRowValueFromGroupValue(field, path[key])
}

export function getGroupValueText(field, fieldType, value) {
  if (value === null || value === undefined) {
    return ''
  }
  if (typeof value === 'boolean') {
    return value ? 'true' : 'false'
  }
  if (fieldType?.toHumanReadableString) {
    try {
      const text = fieldType.toHumanReadableString(field, value)
      if (typeof text === 'string') {
        return text
      }
    } catch (_) {
      // Fall back to the generic object/string rendering below.
    }
  }
  if (typeof value === 'object') {
    if ('value' in value) {
      return value.value
    }
    return JSON.stringify(value)
  }
  return String(value)
}

// Host components provide the `groupByField`, `groupPath` and `groupDisplay` computeds.
export default {
  computed: {
    fieldType() {
      if (!this.groupByField) {
        return null
      }
      return this.$registry.get('field', this.groupByField.type)
    },
    rowValueForGroup() {
      if (!this.groupByField || !this.fieldType) {
        return null
      }
      return getGroupRowValue(
        this.groupByField,
        this.fieldType,
        this.groupPath,
        this.groupDisplay
      )
    },
    isEmptyValue() {
      if (!this.groupByField || !this.fieldType) {
        return true
      }
      return this.fieldType.isEmptyForGrouping(
        this.groupByField,
        this.rowValueForGroup
      )
    },
    groupByComponent() {
      if (this.isEmptyValue || !this.groupByField || !this.fieldType) {
        return null
      }
      if (typeof this.fieldType.getGroupByComponent !== 'function') {
        return null
      }
      return this.fieldType.getGroupByComponent(this.groupByField)
    },
    fallbackValueText() {
      return getGroupValueText(
        this.groupByField,
        this.fieldType,
        this.rowValueForGroup
      )
    },
  },
}
