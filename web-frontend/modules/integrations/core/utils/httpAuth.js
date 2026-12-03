import { HTTPAuthIntegrationType } from '@baserow/modules/integrations/core/integrationTypes'
import { toFormulaStringLiteral } from '@baserow/modules/core/formula'
import parseBaserowFormula from '@baserow/modules/core/formula/parser/parser'
import BaserowFormula from '@baserow/modules/core/formula/parser/generated/BaserowFormula'
import BaserowFormulaExecutionVisitor from '@baserow/modules/core/formula/parser/formulaExecutionVisitor'

/**
 * The HTTP authentication integrations an HTTP request in the application can
 * use: its own and the workspace ones.
 *
 * @param {object} store The Vuex store.
 * @param {object} application The application the request belongs to.
 * @returns {Array} The integrations.
 */
export function getHTTPAuthIntegrations(store, application) {
  if (!application) {
    return []
  }
  return store.getters['integration/getUsableIntegrations'](application).filter(
    ({ type }) => type === HTTPAuthIntegrationType.getType()
  )
}

/**
 * The locked rows an HTTP authentication adds to a request, for the request
 * forms to show where the key goes without showing it.
 *
 * @param {object} context Anything with `$store` and `$registry`, like a
 *  component.
 * @param {object} application The application the request belongs to.
 * @param {number|null} integrationId The integration the request uses.
 * @returns {{integration: object|null, header: object|null, query: object|null}}
 *  The integration, and the locked header row or query parameter row.
 */
export function getHTTPAuthRows(
  { $store, $registry },
  application,
  integrationId
) {
  const empty = { integration: null, header: null, query: null }
  if (!application || !integrationId) {
    return empty
  }
  const integration = $store.getters['integration/getIntegrationById'](
    application,
    integrationId
  )
  if (!integration || integration.type !== HTTPAuthIntegrationType.getType()) {
    return empty
  }
  const placement = $registry
    .get('integration', HTTPAuthIntegrationType.getType())
    .getPlacement(integration)
  const row = {
    name: placement.name,
    prefix: placement.prefix,
    source: integration.name,
    label: placement.label,
  }
  return {
    integration,
    header: placement.in === 'header' ? row : null,
    query: placement.in === 'query' ? row : null,
  }
}

/**
 * Whether a header row of a request is an `Authorization` header, whatever
 * the case of its name.
 *
 * @param {object} row The header row, with its name in `key`.
 * @returns {boolean}
 */
export function isAuthorizationHeader(row) {
  return (row?.key || '').trim().toLowerCase() === 'authorization'
}

// The expressions that only wrap another one, like brackets.
const WRAPPERS = [
  BaserowFormula.BracketsContext,
  BaserowFormula.LeftWhitespaceOrCommentsContext,
  BaserowFormula.RightWhitespaceOrCommentsContext,
]

const unwrap = (expression) => {
  let current = expression
  while (WRAPPERS.some((Wrapper) => current instanceof Wrapper)) {
    current = current.expr()
  }
  return current
}

const isConcat = (expression) =>
  expression instanceof BaserowFormula.FunctionCallContext &&
  expression.func_name().getText().toLowerCase() === 'concat'

const textOf = (literal) =>
  new BaserowFormulaExecutionVisitor(null).processString(literal)

/**
 * The parts of a formula value: its text pieces, and whether something else,
 * like a data reference or a function, comes in between.
 *
 * @param {object} value A formula value, `{ formula, mode }`.
 * @returns {Array|null} The parts in order, each `{ literal }` for a piece of
 *  text, with its position in the formula, or `{ literal: null }` for anything
 *  else. Null when the formula can't be read.
 */
function getFormulaParts(value) {
  const formula = value?.formula || ''
  if (!formula) {
    return []
  }
  if (value.mode === 'raw') {
    return [{ text: formula, start: 0, stop: formula.length - 1, raw: true }]
  }
  let expression
  try {
    expression = unwrap(parseBaserowFormula(formula).expr())
  } catch {
    return null
  }
  const expressions = isConcat(expression)
    ? expression.expr().map(unwrap)
    : [expression]
  return expressions.map((part) =>
    part instanceof BaserowFormula.StringLiteralContext
      ? { text: textOf(part), start: part.start.start, stop: part.stop.stop }
      : { text: null }
  )
}

/**
 * The text of a formula value when it's only text, without data references or
 * functions, like a key typed in.
 *
 * @param {object} value A formula value, `{ formula, mode }`.
 * @returns {string|null} The text, or null when the value isn't only text.
 */
export function getFormulaPlainText(value) {
  const parts = getFormulaParts(value)
  if (parts === null || parts.some(({ text }) => text === null)) {
    return null
  }
  return parts.map(({ text }) => text).join('')
}

/**
 * The text a formula value starts with, before any data reference.
 *
 * @param {object} value A formula value, `{ formula, mode }`.
 * @returns {string} The text, empty when it starts with something else.
 */
export function getFormulaLeadingText(value) {
  return getFormulaParts(value)?.[0]?.text || ''
}

/**
 * The base URL of an HTTP authentication for a request URL: its scheme, host
 * and port. The path isn't kept, as nothing tells the root of the API apart
 * from the resource a request asks for: a base URL of
 * `https://api.example.com/v1/users` would refuse every other request to the
 * same API. It can be narrowed down before the integration is created.
 *
 * @param {object} url The URL of the request, a formula value.
 * @returns {string} The base URL, empty when the URL doesn't start with an
 *  http(s) address.
 */
export function getBaseUrlOfRequest(url) {
  const match = getFormulaLeadingText(url)
    .trim()
    .match(/^https?:\/\/[^/?#\s]+/i)
  if (!match) {
    return ''
  }
  try {
    return new URL(match[0]).origin
  } catch {
    return ''
  }
}

// A word that can be a scheme, like `Bearer` or `Token`: a header token.
const SCHEME = /^([!#$%&'*+.^_`|~0-9A-Za-z-]+)\s+/

// The schemes the form lists, in the case it lists them.
const KNOWN_SCHEMES = ['Bearer', 'Token']

/**
 * The values to create an HTTP authentication with, taken from a request
 * sending its key in an `Authorization` header. It's always the Authorization
 * header type: a first word followed by a space becomes the scheme, like
 * `Bearer` or `Token`, and a value without one is the key alone. The key is
 * only taken when the value is only text, as a data reference isn't a key
 * that can be stored.
 *
 * @param {object} url The URL of the request, a formula value.
 * @param {object} header The `Authorization` header row.
 * @returns {object} The values of the new integration.
 */
export function getHTTPAuthPrefillValues(url, header) {
  const values = { base_url: getBaseUrlOfRequest(url), auth_type: 'bearer' }
  const plainText = getFormulaPlainText(header?.value)
  const text = (plainText ?? getFormulaLeadingText(header?.value)).trimStart()
  if (plainText !== null && !text.trim()) {
    // Nothing typed yet: the type's own default scheme.
    return values
  }
  const word = text.match(SCHEME)?.[1]
  values.scheme = word
    ? KNOWN_SCHEMES.find(
        (known) => known.toLowerCase() === word.toLowerCase()
      ) || word
    : ''
  if (plainText !== null) {
    const key = (word ? text.replace(SCHEME, '') : text).trim()
    if (key) {
      values.key = key
    }
  }
  return values
}

/**
 * The URL of a request relative to the base URL of its HTTP authentication,
 * like `/users` for `https://api.example.com/users`. A URL that isn't on the
 * base URL is kept as it is: the request refuses it, and it's for the user to
 * change.
 *
 * @param {object} url The URL of the request, a formula value.
 * @param {string} baseUrl The base URL of the HTTP authentication.
 * @returns {object} The new URL, a formula value.
 */
export function getURLRelativeToBaseUrl(url, baseUrl) {
  const parts = getFormulaParts(url)
  const leading = parts?.[0]
  const base = (baseUrl || '').replace(/\/+$/, '')
  if (!leading?.text || !base) {
    return url
  }
  const text = leading.text.trimStart()
  const rest = text.slice(base.length)
  // The scheme and host are the same whatever their case, the path is not:
  // the request compares it as it is.
  const origin = base.match(/^https?:\/\/[^/?#]+/i)?.[0] || ''
  if (
    text.slice(0, origin.length).toLowerCase() !== origin.toLowerCase() ||
    text.slice(origin.length, base.length) !== base.slice(origin.length) ||
    !/^($|[/?#])/.test(rest)
  ) {
    return url
  }
  // Alone, the base URL itself is its root. Followed by something else, like a
  // data reference giving the path, nothing must come before it.
  const path = rest || (parts.length === 1 ? '/' : '')
  if (leading.raw) {
    return { ...url, formula: path }
  }
  const formula = url.formula
  return {
    ...url,
    formula:
      formula.slice(0, leading.start) +
      toFormulaStringLiteral(path) +
      formula.slice(leading.stop + 1),
  }
}
