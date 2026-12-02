import { getFormulaReferences } from '@baserow/modules/core/formula/references'

/** Remove only deleted input references, preserving text and other expressions. */
export function removeActionInputReferences(value, removedIds) {
  if (!removedIds.length || value === null || typeof value !== 'object')
    return value
  if (Array.isArray(value))
    return value.map((item) => removeActionInputReferences(item, removedIds))
  if (typeof value.formula === 'string' && value.mode) {
    if (!value.formula || value.mode === 'raw') return value
    const removedPaths = new Set(removedIds.map((id) => `tool_input.${id}`))
    const removed = getFormulaReferences(value).filter(({ path }) =>
      removedPaths.has(path)
    )
    if (!removed.length) return value
    let formula = value.formula
    for (const { start, end } of removed.reverse())
      formula = `${formula.slice(0, start)}''${formula.slice(end)}`
    if (formula.trim() === "''") formula = ''
    return { ...value, formula }
  }
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [
      key,
      removeActionInputReferences(item, removedIds),
    ])
  )
}
