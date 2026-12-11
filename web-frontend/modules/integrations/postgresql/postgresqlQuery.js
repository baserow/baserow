/**
 * The values of a PostgreSQL query are formulas, shown as chips in its editor.
 * The query keeps a `:key` placeholder where each sits, and the formula is the
 * query's parameter of that key: it's sent apart from the SQL, never written
 * into it.
 */

// A `:name` placeholder, but not the second colon of a `::type` cast. Like the
// backend's, it also matches inside quotes or a comment, where it's refused.
const PLACEHOLDER_PATTERN = /(?<!:):([A-Za-z_][A-Za-z0-9_]*)/g

// The key a new value is given, followed by a number.
export const VALUE_KEY_PREFIX = 'value_'

/**
 * Splits a query into its text and its values: each `:key` placeholder that
 * has a parameter is a value, anything else stays text.
 *
 * @param {string} query The query.
 * @param {Array<string>} keys The keys of the query's parameters.
 * @returns {Array<Object>} Pieces of `{ text }` and `{ key }`, in order.
 */
export const splitQuery = (query, keys) => {
  const known = new Set(keys)
  const pieces = []
  let last = 0
  for (const match of (query || '').matchAll(PLACEHOLDER_PATTERN)) {
    if (!known.has(match[1])) {
      continue
    }
    if (match.index > last) {
      pieces.push({ text: query.slice(last, match.index) })
    }
    pieces.push({ key: match[1] })
    last = match.index + match[0].length
  }
  if (last < (query || '').length) {
    pieces.push({ text: query.slice(last) })
  }
  return pieces
}

/**
 * @param {Array<Object>} pieces Pieces of `{ text }` and `{ key }`.
 * @returns {string} The query, with a `:key` placeholder for each value.
 */
export const joinQuery = (pieces) =>
  pieces.map((piece) => (piece.key ? `:${piece.key}` : piece.text)).join('')

/**
 * @param {string} query The query.
 * @returns {Set<string>} The name of each `:name` placeholder in the query.
 */
export const placeholderNames = (query) =>
  new Set(
    Array.from((query || '').matchAll(PLACEHOLDER_PATTERN), (match) => match[1])
  )

/**
 * @param {Array<string>} keys The keys already used.
 * @returns {string} The key of a new value: the next free `value_<n>`.
 */
export const nextValueKey = (keys) => {
  const numbers = keys
    .filter((key) => key.startsWith(VALUE_KEY_PREFIX))
    .map((key) => parseInt(key.slice(VALUE_KEY_PREFIX.length), 10))
    .filter((number) => Number.isInteger(number))
  return `${VALUE_KEY_PREFIX}${Math.max(0, ...numbers) + 1}`
}

/**
 * Returns where the string, quoted name or comment starting at `index` ends, or
 * null when none starts there.
 */
const textEnd = (text, index) => {
  const rest = text.slice(index)
  const dollar = rest.match(/^\$([A-Za-z_][A-Za-z0-9_]*)?\$/)
  const [open, close, doubled] = dollar
    ? [dollar[0], dollar[0], false]
    : [
        ["'", "'", true],
        ['"', '"', true],
        ['--', '\n', false],
        ['/*', '*/', false],
      ].find(([opening]) => rest.startsWith(opening)) || []
  if (!open) {
    return null
  }
  let position = index + open.length
  while (position < text.length) {
    const found = text.indexOf(close, position)
    if (found === -1) {
      break
    }
    // A doubled quote is a quote inside the string, not its end.
    if (doubled && text[found + 1] === close) {
      position = found + 2
      continue
    }
    return found + close.length
  }
  return text.length
}

/**
 * Finds the values written inside a string, a quoted name or a comment of the
 * query. There they'd be text instead of values, so the query refuses them.
 *
 * @param {string} query The query.
 * @param {Array<string>} keys The keys of the query's parameters.
 * @returns {Set<string>} The keys of the values that are text.
 */
export const valuesInText = (query, keys) => {
  const known = new Set(keys)
  const found = new Set()
  const text = query || ''
  let index = 0
  while (index < text.length) {
    const end = textEnd(text, index)
    if (end === null) {
      index += 1
      continue
    }
    for (const match of text.slice(index, end).matchAll(PLACEHOLDER_PATTERN)) {
      if (known.has(match[1])) {
        found.add(match[1])
      }
    }
    index = end
  }
  return found
}

// The operators a value follows, like `=` in `id = 1`.
const VALUE_OPERATORS = new Set([
  '=',
  '<>',
  '!=',
  '<',
  '>',
  '<=',
  '>=',
  '||',
  '+',
  '-',
  '*',
  '/',
])

// The keywords a value follows, like LIMIT in `LIMIT 10`.
const VALUE_KEYWORDS = new Set([
  'LIKE',
  'ILIKE',
  'IN',
  'LIMIT',
  'OFFSET',
  'BETWEEN',
  'THEN',
  'ELSE',
  'WHEN',
])

// The keywords a list of columns follows, where `*` is every column.
const COLUMN_LIST_KEYWORDS = new Set(['SELECT', 'DISTINCT', 'ALL', 'RETURNING'])

// A word, a number, an operator, or a single other character.
const TOKEN_PATTERN =
  /[A-Za-z_][A-Za-z0-9_$]*|\d+(?:\.\d*)?|[<>=!|+\-*/%^~&#@:]+|\S/y

/**
 * Splits the SQL before the caret into its tokens, leaving out the strings,
 * quoted names and comments.
 *
 * @param {string} text The SQL before the caret.
 * @returns {Array<string>|null} The tokens, or null when the caret is inside a
 *   string, a quoted name or a comment.
 */
const tokenize = (text) => {
  const tokens = []
  let index = 0
  while (index < text.length) {
    if (/\s/.test(text[index])) {
      index += 1
      continue
    }
    const end = textEnd(text, index)
    if (end !== null) {
      if (end === text.length && !isClosed(text.slice(index))) {
        return null
      }
      // A string or a quoted name is a value of its own.
      tokens.push('x')
      index = end
      continue
    }
    TOKEN_PATTERN.lastIndex = index
    const [token] = TOKEN_PATTERN.exec(text)
    tokens.push(token)
    index += token.length
  }
  return tokens
}

/**
 * Whether a string, quoted name or comment that ends the SQL is closed.
 */
const isClosed = (part) => {
  if (part.startsWith('--')) {
    return part.endsWith('\n')
  }
  if (part.startsWith('/*')) {
    return part.length > 3 && part.endsWith('*/')
  }
  if (part.startsWith('$')) {
    const tag = part.match(/^\$[A-Za-z0-9_]*\$/)[0]
    return part.length >= tag.length * 2 && part.endsWith(tag)
  }
  // A quote is closed by an odd run of quotes after the first: the others
  // are doubled quotes inside it.
  const quote = part[0]
  const run = part.slice(1).match(new RegExp(`${quote}*$`))[0].length
  return run % 2 === 1
}

/**
 * Tells whether the SQL before the caret ends where a value usually goes: after
 * an operator, an opening bracket, a comma between brackets, or a keyword like
 * LIKE, IN or LIMIT. Inside a string or a comment, a value can't go.
 *
 * @param {string} text The SQL before the caret.
 * @returns {boolean} Whether a value usually goes there.
 */
export const expectsValue = (text) => {
  const tokens = tokenize(text || '')
  if (!tokens || !tokens.length) {
    return false
  }
  const upper = tokens.map((token) => token.toUpperCase())
  const last = upper.at(-1)
  // A keyword counts once it's written out: `IN` could still become `INNER`.
  if (/^[A-Z_]/.test(last) && !/\s$/.test(text)) {
    return false
  }
  // `*` multiplies a value, as in `price *`. After SELECT, a comma, a bracket
  // or `table.`, it's every column.
  if (last === '*') {
    const before = upper.at(-2) || ''
    return (
      (/^[A-Z_0-9]/.test(before) && !COLUMN_LIST_KEYWORDS.has(before)) ||
      before === ')'
    )
  }
  if (VALUE_OPERATORS.has(last) || VALUE_KEYWORDS.has(last) || last === '(') {
    return true
  }
  if (last === ',') {
    let depth = 0
    upper.forEach((token) => {
      depth += token === '(' ? 1 : token === ')' ? -1 : 0
    })
    return depth > 0
  }
  // `IS DISTINCT FROM`, and the AND of `BETWEEN 1 AND`.
  if (last === 'FROM') {
    return upper.at(-2) === 'DISTINCT'
  }
  if (last === 'AND') {
    return upper.at(-3) === 'BETWEEN'
  }
  return false
}
