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

/**
 * Applies a field save whose editor closed before the save finished. The open
 * table refreshes its rows before the callback commits the change. A table
 * that is no longer open has no rows to refresh, so the change is committed
 * straight away while the field store still holds that table, and dropped
 * otherwise, since opening the table again fetches its fields. The refresh is
 * queued, so the field store is checked again when it ends, and `dropped` runs
 * when the change is dropped then. Returns whether the change is applied or
 * queued.
 */
export async function applyFieldSaveOfClosedEditor(
  { $store, $bus },
  table,
  event
) {
  if ($store.getters['table/getSelectedId'] === table.id) {
    const callback = async () => {
      if ($store.getters['field/isLoadedForTable'](table.id)) {
        await event.callback()
      } else {
        await event.dropped?.()
      }
    }
    $bus.$emit('table-refresh', { ...event, tableId: table.id, callback })
  } else if ($store.getters['field/isLoadedForTable'](table.id)) {
    await event.callback()
  } else {
    return false
  }
  return true
}
