/**
 * Find the primary field in a list of fields.
 * If no primary field is found, return the first field.
 * @param fields
 * @returns {*}
 */
export function getPrimaryOrFirstField(fields) {
  const primaryField = fields.find((field) => field.primary)
  return primaryField || fields[0]
}

/** The registry order determines the default operator for a new condition. */
export function getFirstCompatibleFilterType(field, filterTypes) {
  return Object.values(filterTypes).find((type) =>
    type.fieldIsCompatible(field)
  )
}

export function hasCompatibleFilterTypes(field, filterTypes) {
  return getFirstCompatibleFilterType(field, filterTypes) !== undefined
}

/**
 * Unique key used in combination with the `SelectRowModal`.
 */
export function getPersistentFieldOptionsKey(fieldId) {
  return `link-row-${fieldId}`
}
