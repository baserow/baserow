export const ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE =
  'ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE'

export function canGenerateAIFieldValues(
  { $hasPermission, $registry },
  field,
  table,
  workspaceId
) {
  return (
    $hasPermission('database.table.update_row', table, workspaceId) &&
    $registry.get('field', field.type).canWriteFieldValues(field)
  )
}

/**
 * Updates the local AI-field error state when generation reaches the backend
 * with a model that became unavailable before the client received its realtime
 * field update.
 */
export function setAIFieldErrorFromGenerationError(
  store,
  field,
  error,
  localizedMessage
) {
  const response = error?.response?.data
  if (response?.error !== ERROR_MODEL_DOES_NOT_BELONG_TO_TYPE) {
    return false
  }

  store.dispatch('field/setItemError', {
    field,
    value: localizedMessage,
  })
  return true
}
