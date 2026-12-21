import TableService from '@baserow/modules/database/services/table'
import ViewService from '@baserow/modules/database/services/view'

/**
 * The cell texts of a simple table as the rows of a new Baserow table, with
 * the field names first. A header row gives the names; without one every row
 * is data and the fields are numbered. Names are made unique, because a table
 * can't have two fields with the same name.
 *
 * @param {import('@tiptap/pm/model').Node} table The table node.
 * @param {(n: number) => string} fallbackName Names an unnamed field.
 * @return {string[][]} The names, then one list of texts per row.
 */
export function tableToRows(table, fallbackName) {
  const rows = []
  table.forEach((row) => {
    const cells = []
    row.forEach((cell) => cells.push(cell.textContent.trim()))
    rows.push(cells)
  })
  const width = Math.max(1, ...rows.map((r) => r.length))
  const padded = rows.map((r) => [...r, ...Array(width - r.length).fill('')])
  // A header column alone also starts the first row with a header cell.
  let hasHeader = table.childCount > 0
  table.firstChild?.forEach((cell) => {
    if (cell.type.name !== 'tableHeader') hasHeader = false
  })
  const header = hasHeader ? padded.shift() : []
  // Baserow reserves "id" and "order", and names are at most 255 characters.
  const used = new Set(['id', 'order'])
  const names = Array.from({ length: width }, (_, i) => {
    const base = (header[i] || fallbackName(i + 1)).slice(0, 250)
    let name = base
    for (let n = 2; used.has(name.toLowerCase()); n++) name = `${base} ${n}`
    used.add(name.toLowerCase())
    return name
  })
  return [names, ...padded]
}

/**
 * The text of the heading right above the table, which names the new table,
 * like "Who to ask" for the table under that heading.
 */
export function headingAbove(doc, pos) {
  let heading = ''
  doc.forEach((node, offset) => {
    if (offset >= pos) return
    heading = node.type.name === 'heading' ? node.textContent.trim() : ''
  })
  return heading
}

// Finds the table again after the request, as others may have edited the page
// in the meantime: where it was, or else the only table with the same text.
function findTable(doc, pos, text) {
  const at = doc.nodeAt(pos)
  if (at?.type.name === 'table' && at.textContent === text) return pos
  const found = []
  doc.descendants((node, nodePos) => {
    if (node.type.name === 'table') {
      if (node.textContent === text) found.push(nodePos)
      return false
    }
  })
  return found.length === 1 ? found[0] : null
}

/**
 * Turns the simple table at `pos` into a Baserow table in `database`, and
 * puts a database view block showing it in its place.
 *
 * @return The new table, and whether the block replaced the simple table.
 */
export async function convertTableToDatabase({
  editor,
  client,
  store,
  i18n,
  database,
  pos,
}) {
  const node = editor.state.doc.nodeAt(pos)
  const text = node.textContent
  const rows = tableToRows(node, (n) =>
    i18n.t('docsTableMenu.fieldName', { n })
  )
  const name =
    headingAbove(editor.state.doc, pos) || i18n.t('docsTableMenu.tableName')
  const { data: table } = await TableService(client).createSync(
    database.id,
    { name },
    rows,
    true
  )
  store.dispatch('table/forceUpsert', { database, data: table })
  // The table exists now, so the block goes in even without its view; the
  // block then lets people pick one.
  let viewId = null
  try {
    const { data: views } = await ViewService(client).fetchAll(
      table.id,
      false,
      false,
      false,
      false,
      false,
      null,
      'grid'
    )
    viewId = views[0]?.id ?? null
  } catch {}
  if (editor.isDestroyed) return { table, replaced: false }
  const at = findTable(editor.state.doc, pos, text)
  // The table was changed or deleted meanwhile, or several match; the new
  // database table stays.
  if (at === null) return { table, replaced: false }
  const tableNode = editor.state.doc.nodeAt(at)
  editor
    .chain()
    .focus()
    .insertContentAt(
      { from: at, to: at + tableNode.nodeSize },
      {
        type: 'databaseView',
        attrs: {
          databaseId: database.id,
          tableId: table.id,
          viewId,
        },
      }
    )
    .run()
  return { table, replaced: true }
}
