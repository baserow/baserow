import sample from 'lodash/sample'

export function getFormulaPrompt(hierarchy, allowAdvanced, t) {
  const fields = new Map()
  const references = []
  function collect(nodes, prefix, parentLabel) {
    for (const node of nodes || []) {
      if (references.length >= 256) return
      const key = node.identifier || node.name
      const path = prefix ? `${prefix}.${key}` : key
      if (!path || path.length > 1024) continue
      const label = parentLabel ? `${parentLabel} / ${node.name}` : node.name
      if (prefix) {
        // Only suggest a short field name when it identifies a single reference.
        const name = String(node.name ?? '').trim()
        fields.set(name, fields.has(name) || key === 'id' ? null : node.type)
        references.push({
          path,
          name: label.slice(-255),
          type: node.type || 'unknown',
        })
      }
      if (node.type === 'array') {
        if (references.length < 256 && path.length <= 1022) {
          references.push({
            path: path + '.*',
            name: label.slice(-255),
            type: node.node_type || 'unknown',
          })
          collect(node.nodes, path + '.*', label)
        }
      } else {
        collect(node.nodes, path, label)
      }
    }
  }
  collect(hierarchy.find((group) => group.type === 'data')?.nodes, '', '')
  const field = sample(
    [...fields].filter(
      ([name, type]) =>
        name.length > 0 &&
        name.length <= 32 &&
        ['string', 'number', 'integer', 'boolean'].includes(type)
    )
  )
  const suggestions = []
  if (field) {
    const [name, type] = field
    const key =
      type === 'boolean' && allowAdvanced
        ? 'yesNoSuggestion'
        : 'useValueSuggestion'
    suggestions.push(t('formulaInputField.' + key, { name }))
  }
  const greeting = t('formulaInputField.greetingSuggestion')
  if (allowAdvanced) {
    suggestions.push(
      sample([
        t('formulaInputField.todaySuggestion'),
        t('formulaInputField.yearSuggestion'),
      ])
    )
  }
  if (suggestions.length < 2) suggestions.push(greeting)
  return { references, suggestions }
}
