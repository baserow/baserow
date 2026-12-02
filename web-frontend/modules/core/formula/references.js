import parseBaserowFormula from '@baserow/modules/core/formula/parser/parser'
import BaserowFormula from '@baserow/modules/core/formula/parser/generated/BaserowFormula'
import BaserowFormulaVisitor from '@baserow/modules/core/formula/parser/generated/BaserowFormulaVisitor'
import BaserowFormulaExecutionVisitor from '@baserow/modules/core/formula/parser/formulaExecutionVisitor'

function wrapsExpression(ctx) {
  return (
    ctx instanceof BaserowFormula.BracketsContext ||
    ctx instanceof BaserowFormula.LeftWhitespaceOrCommentsContext ||
    ctx instanceof BaserowFormula.RightWhitespaceOrCommentsContext
  )
}

function unwrap(expression) {
  while (wrapsExpression(expression)) expression = expression.expr()
  return expression
}

/** Follow a value through wrappers and the possible result branches of if(). */
function referenceUsage(expression) {
  const parent = expression.parentCtx
  if (parent instanceof BaserowFormula.RootContext) return 'result'
  if (wrapsExpression(parent)) return referenceUsage(parent)
  if (!(parent instanceof BaserowFormula.FunctionCallContext)) return null

  const name = parent.func_name().getText().toLowerCase()
  const [first, whenTrue, whenFalse] = parent.expr()
  if (name === 'get_property' && expression === first) return 'object'
  if (name !== 'if' || (expression !== whenTrue && expression !== whenFalse))
    return null

  const predicate = unwrap(first)
  if (
    predicate instanceof BaserowFormula.BooleanLiteralContext &&
    expression !== (predicate.TRUE() ? whenTrue : whenFalse)
  )
    return null
  return referenceUsage(parent)
}

class FormulaReferenceVisitor extends BaserowFormulaVisitor {
  constructor() {
    super()
    this.references = []
    this.literalVisitor = new BaserowFormulaExecutionVisitor(null)
  }

  visitFunctionCall(ctx) {
    if (
      ctx.func_name().getText().toLowerCase() === 'get' &&
      ctx.expr().length === 1
    ) {
      const literal = unwrap(ctx.expr()[0])
      if (literal instanceof BaserowFormula.StringLiteralContext) {
        this.references.push({
          path: this.literalVisitor.visitStringLiteral(literal),
          start: ctx.start.start,
          end: ctx.stop.stop + 1,
          usage: referenceUsage(ctx),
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
