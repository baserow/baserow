import sampleSize from 'lodash/sampleSize'

export function getFormulaPromptReferences(hierarchy) {
  const references = []
  function collect(nodes, prefix, parentLabel) {
    for (const node of nodes || []) {
      if (references.length >= 256) return
      const key = node.identifier || node.name
      const path = prefix ? `${prefix}.${key}` : key
      if (!path || path.length > 1024) continue
      const label = parentLabel ? `${parentLabel} / ${node.name}` : node.name
      if (prefix) {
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
  return references
}

export function runtimeFormulaSuggestions(references, allowAdvanced, t) {
  const examples = sampleSize(
    references.filter(({ type }) =>
      ['string', 'number', 'integer', 'boolean'].includes(type)
    ),
    3
  )
  if (!examples.length) {
    if (!allowAdvanced) return [t('formulaInputField.greetingSuggestion')]
    return [
      t('formulaInputField.todaySuggestion'),
      t('formulaInputField.yearSuggestion'),
    ]
  }
  return examples.map(({ name, type }) => {
    const key =
      allowAdvanced && ['number', 'integer'].includes(type)
        ? 'doubleSuggestion'
        : allowAdvanced && type === 'boolean'
          ? 'yesNoSuggestion'
          : 'useValueSuggestion'
    return t('formulaInputField.' + key, { name })
  })
}
