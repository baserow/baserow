import { TextSelection } from '@tiptap/pm/state'
import { CellSelection, isInTable, selectedRect } from '@tiptap/pm/tables'

/**
 * Toggles the header state of the table's first row or column, wherever the
 * selection is in the table, and keeps a text cursor where it was.
 */
const toggleHeader = (type) => (chain) => {
  let cursor = null
  return chain
    .command(({ state, tr }) => {
      if (!isInTable(state)) {
        return false
      }
      if (!(tr.selection instanceof CellSelection)) {
        cursor = tr.selection.from
      }
      const rect = selectedRect(state)
      const $cell = tr.doc.resolve(
        rect.tableStart + rect.map.positionAt(0, 0, rect.table)
      )
      tr.setSelection(
        type === 'row'
          ? CellSelection.rowSelection($cell)
          : CellSelection.colSelection($cell)
      )
      return true
    })
    .command(({ commands }) =>
      type === 'row'
        ? commands.toggleHeaderRow()
        : commands.toggleHeaderColumn()
    )
    .command(({ tr }) => {
      if (cursor !== null) {
        tr.setSelection(
          TextSelection.near(tr.doc.resolve(tr.mapping.map(cursor)))
        )
      }
      return true
    })
}

/**
 * Every table action, defined once for the table `⋯` menu and the row and
 * column grip menus. `run` receives a chain on the table selection, and
 * `target` tells where the cursor goes after a row or column was selected.
 */
const TABLE_ACTIONS = {
  insertRowAbove: {
    icon: 'iconoir-arrow-up',
    target: (r) => [r.top - 1, 0],
    run: (chain) => chain.addRowBefore(),
  },
  insertRowBelow: {
    icon: 'iconoir-arrow-down',
    target: (r) => [r.bottom, 0],
    run: (chain) => chain.addRowAfter(),
  },
  insertColumnLeft: {
    icon: 'iconoir-arrow-left',
    target: (r) => [0, r.left - 1],
    run: (chain) => chain.addColumnBefore(),
  },
  insertColumnRight: {
    icon: 'iconoir-arrow-right',
    target: (r) => [0, r.right],
    run: (chain) => chain.addColumnAfter(),
  },
  toggleHeaderRow: {
    icon: 'iconoir-table-rows',
    run: toggleHeader('row'),
  },
  toggleHeaderColumn: {
    icon: 'iconoir-view-columns-2',
    run: toggleHeader('column'),
  },
  deleteRow: {
    icon: 'iconoir-bin',
    danger: true,
    run: (chain) => chain.deleteRow(),
  },
  deleteColumn: {
    icon: 'iconoir-bin',
    danger: true,
    run: (chain) => chain.deleteColumn(),
  },
  deleteTable: {
    icon: 'iconoir-bin',
    danger: true,
    run: (chain) => chain.deleteTable(),
  },
}

/**
 * The actions a menu lists. `scope` is 'table' for the `⋯` menu, or 'row' or
 * 'column' for a grip menu. The header toggles always apply to the first row
 * or column, so grips offer them only on that line.
 */
export function getTableActions(i18n, scope, index = 0) {
  const keys = {
    table: [
      'insertRowBelow',
      'insertColumnRight',
      'toggleHeaderRow',
      'toggleHeaderColumn',
      'deleteRow',
      'deleteColumn',
      'deleteTable',
    ],
    row: [
      'insertRowAbove',
      'insertRowBelow',
      ...(index === 0 ? ['toggleHeaderRow'] : []),
      'deleteRow',
    ],
    column: [
      'insertColumnLeft',
      'insertColumnRight',
      ...(index === 0 ? ['toggleHeaderColumn'] : []),
      'deleteColumn',
    ],
  }[scope]
  return keys.map((key) => ({
    key,
    label: i18n.t(`docsTableMenu.${key}`),
    ...TABLE_ACTIONS[key],
  }))
}

/**
 * Leaves a cursor in one cell instead of a selected row or column, so typing
 * next never replaces a whole line. `target` picks the cell from the selected
 * rectangle; by default its first cell.
 */
export function placeCursor(editor, target = (r) => [r.top, r.left]) {
  const { state, view } = editor
  if (!(state.selection instanceof CellSelection)) {
    return
  }
  const rect = selectedRect(state)
  const [row, col] = target(rect)
  const pos = rect.tableStart + rect.map.positionAt(row, col, rect.table)
  view.dispatch(
    state.tr.setSelection(TextSelection.near(state.doc.resolve(pos + 1)))
  )
}

/**
 * Runs `action` on a chain that first applies the `select` command, if any,
 * then leaves the cursor in one cell and focus in the editor.
 */
export function runTableAction(editor, action, select) {
  const chain = editor.chain().focus()
  if (select) {
    chain.command(select)
  }
  action.run(chain).run()
  placeCursor(editor, action.target)
}

/**
 * Arrow keys move the focus between the items of a menu, stopping at its ends.
 */
export function onMenuKeyDown(event) {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') {
    return
  }
  event.preventDefault()
  const items = [...event.currentTarget.querySelectorAll('[role="menuitem"]')]
  const index = items.indexOf(document.activeElement)
  const step = event.key === 'ArrowDown' ? 1 : -1
  items[Math.min(items.length - 1, Math.max(0, index + step))]?.focus()
}
