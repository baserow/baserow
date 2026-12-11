import parseBaserowFormula from '@baserow/modules/core/formula/parser/parser'
import { ToTipTapVisitor } from '@baserow/modules/core/formula/tiptap/toTipTapVisitor'
import { RuntimeFunctionCollection } from '@baserow/modules/core/functionCollection'

/**
 * The text of a formula as its input shows it: the text in simple mode, with
 * each data reference as `{path}`, and the formula itself in advanced mode.
 */
export const getFormulaText = (app, { formula, mode }) => {
  if (mode === 'advanced') {
    return formula
  }
  const toText = (node) => {
    if (node.type === 'text') {
      return node.text.replaceAll('\u200B', '')
    }
    if (node.attrs?.path) {
      return `{${node.attrs.path}}`
    }
    if (node.type === 'newLine' || node.type === 'hardBreak') {
      return ' '
    }
    return (node.content || []).map(toText).join('')
  }
  try {
    const tree = parseBaserowFormula(formula, false)
    const functions = new RuntimeFunctionCollection(app.$registry)
    return toText(new ToTipTapVisitor(functions).visit(tree))
  } catch {
    return formula
  }
}

/**
 * A data path by its last two steps, like "1 › name", when nothing names it.
 *
 * @param {string} path The data path, like `data_source.1.name`.
 * @returns {string} The label.
 */
export const getDefaultPathLabel = (path) =>
  path.split('.').slice(-2).join(' › ')

/**
 * A formula as its chip shows it: its text, with each piece of data by its
 * label, like "Parameter › id".
 *
 * @param {Object} app The app, with its `$registry`.
 * @param {Object} formula The formula, with its `formula` and `mode`.
 * @param {Function} getPathLabel Names a data path, e.g. by the titles its
 *   application gives it.
 * @returns {string} The label, empty when there is no formula.
 */
export const getFormulaLabel = (
  app,
  formula,
  getPathLabel = getDefaultPathLabel
) => {
  if (!formula?.formula) {
    return ''
  }
  return getFormulaText(app, formula)
    .replace(/\{([^}]*)\}/g, (_, path) => getPathLabel(path))
    .trim()
}

/**
 * @param {Object} app The app, with its `$registry`.
 * @param {Object} formula The formula, with its `formula` and `mode`.
 * @returns {Array<string>} The data paths the formula reads, in order.
 */
export const getFormulaPaths = (app, formula) => {
  if (!formula?.formula || formula.mode === 'advanced') {
    return []
  }
  return Array.from(
    getFormulaText(app, formula).matchAll(/\{([^}]*)\}/g),
    (match) => match[1]
  )
}
