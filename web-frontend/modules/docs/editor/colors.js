/**
 * The colours text, highlights and callouts can have, like Notion's. Pages
 * store these names, never CSS values, so the palette can change later.
 * `docs.scss` maps each name to a `$palette-*` family.
 */
export const DOCS_COLORS = [
  'gray',
  'red',
  'yellow',
  'green',
  'cyan',
  'blue',
  'purple',
  'pink',
]

export const isDocsColor = (value) => DOCS_COLORS.includes(value)
