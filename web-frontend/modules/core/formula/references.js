import parseBaserowFormula from '@baserow/modules/core/formula/parser/parser'
import BaserowFormula from '@baserow/modules/core/formula/parser/generated/BaserowFormula'
import BaserowFormulaVisitor from '@baserow/modules/core/formula/parser/generated/BaserowFormulaVisitor'
import BaserowFormulaExecutionVisitor from '@baserow/modules/core/formula/parser/formulaExecutionVisitor'

class FormulaReferenceVisitor extends BaserowFormulaVisitor {
  constructor() {
    super()
    this.references = []
    // Only literals/wrappers can resolve here: no function registry or context.
    this.literalVisitor = new BaserowFormulaExecutionVisitor(null)
  }

  visitRoot(ctx) {
    let expression = ctx.expr()
    // Parentheses, whitespace and comments preserve the expression's value.
    while (
      expression instanceof BaserowFormula.BracketsContext ||
      expression instanceof BaserowFormula.LeftWhitespaceOrCommentsContext ||
      expression instanceof BaserowFormula.RightWhitespaceOrCommentsContext
    ) {
      expression = expression.expr()
    }
    this.rootExpression = expression
    return this.visitChildren(ctx)
  }

  visitFunctionCall(ctx) {
    if (
      ctx.func_name().getText().toLowerCase() === 'get' &&
      ctx.expr().length === 1
    ) {
      let path
      try {
        path = ctx.expr()[0].accept(this.literalVisitor)
      } catch {
        // Only static paths identify an input without executing the formula.
      }
      if (typeof path === 'string') {
        this.references.push({
          path,
          start: ctx.start.start,
          end: ctx.stop.stop + 1,
          isResult: ctx === this.rootExpression,
        })
        return
      }
    }
    return this.visitChildren(ctx)
  }
}

/** Find literal get() references without mistaking quoted text for a formula. */
export function getFormulaReferences(value) {
  if (!value?.formula || value.mode === 'raw') return []
  const visitor = new FormulaReferenceVisitor()
  try {
    visitor.visit(parseBaserowFormula(value.formula))
  } catch {
    // An unfinished formula will be handled by the formula editor.
    return []
  }
  return visitor.references
}
