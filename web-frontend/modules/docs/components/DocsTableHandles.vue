<template>
  <div ref="root" class="docs-table-handles">
    <template v-if="hover">
      <button
        ref="columnGrip"
        type="button"
        class="docs-table-handles__grip docs-table-handles__grip--column"
        :class="{ 'docs-table-handles__grip--active': menu === 'column' }"
        :style="{
          left: `${hover.col.left + hover.col.width / 2 - 12}px`,
          top: `${hover.table.top - 8}px`,
        }"
        :aria-label="$t('docsTableMenu.columnOptions')"
        aria-haspopup="menu"
        :aria-expanded="menu === 'column'"
        @mousedown.prevent="startDrag('column', $event)"
        @click="onGripClick('column', $event)"
      >
        <i class="iconoir-more-horiz" aria-hidden="true"></i>
      </button>
      <button
        ref="rowGrip"
        type="button"
        class="docs-table-handles__grip docs-table-handles__grip--row"
        :class="{ 'docs-table-handles__grip--active': menu === 'row' }"
        :style="{
          left: `${hover.table.left - 8}px`,
          top: `${hover.row.top + hover.row.height / 2 - 12}px`,
        }"
        :aria-label="$t('docsTableMenu.rowOptions')"
        aria-haspopup="menu"
        :aria-expanded="menu === 'row'"
        @mousedown.prevent="startDrag('row', $event)"
        @click="onGripClick('row', $event)"
      >
        <i class="iconoir-more-vert" aria-hidden="true"></i>
      </button>
      <!-- Hidden while a menu is open, so a click on the menu never adds. -->
      <template v-if="!menu">
        <button
          v-tooltip="$t('docsTableMenu.addRow')"
          type="button"
          class="docs-table-handles__add docs-table-handles__add--row"
          :style="{
            left: `${hover.table.left}px`,
            top: `${hover.table.top + hover.table.height + 4}px`,
            width: `${hover.table.width}px`,
          }"
          :aria-label="$t('docsTableMenu.addRow')"
          @mousedown.prevent
          @click="addAtEnd('row')"
        >
          <i class="iconoir-plus" aria-hidden="true"></i>
        </button>
        <button
          v-tooltip="$t('docsTableMenu.addColumn')"
          type="button"
          class="docs-table-handles__add docs-table-handles__add--column"
          :style="{
            left: `${hover.table.left + hover.table.width + 4}px`,
            top: `${hover.table.top}px`,
            height: `${hover.table.height}px`,
          }"
          :aria-label="$t('docsTableMenu.addColumn')"
          @mousedown.prevent
          @click="addAtEnd('column')"
        >
          <i class="iconoir-plus" aria-hidden="true"></i>
        </button>
      </template>
      <div
        v-if="drag?.indicator"
        class="docs-table-handles__drop"
        :class="`docs-table-handles__drop--${drag.type}`"
        :style="drag.indicator"
      ></div>
      <div
        v-if="menu"
        ref="menuList"
        role="menu"
        class="docs-slash-menu docs-table-handles__menu"
        :aria-label="
          $t(
            menu === 'row'
              ? 'docsTableMenu.rowOptions'
              : 'docsTableMenu.columnOptions'
          )
        "
        :style="menuStyle"
        @keydown="onMenuKeyDown"
      >
        <button
          v-for="action in actions"
          :key="action.key"
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          :class="{ 'docs-table-menu__item--danger': action.danger }"
          @mousedown.prevent
          @click="run(action)"
        >
          <i
            class="docs-slash-menu__icon"
            :class="action.icon"
            aria-hidden="true"
          ></i>
          {{ action.label }}
        </button>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useNuxtApp } from '#imports'
import { TextSelection } from '@tiptap/pm/state'
import {
  CellSelection,
  cellAround,
  moveTableColumn,
  moveTableRow,
} from '@tiptap/pm/tables'

import {
  getTableActions,
  onMenuKeyDown,
  placeCursor,
  runTableAction,
} from '@baserow/modules/docs/editor/tableActions'
import { useMenuInView } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  editor: { type: Object, required: true },
})

// Tells the editor when a grip menu is open, so it can hide the formatting menu.
const emit = defineEmits(['menu-open'])

const { $i18n } = useNuxtApp()
const root = ref(null)
const menuList = ref(null)
const rowGrip = ref(null)
const columnGrip = ref(null)
// Geometry of the hovered cell's row, column and table, relative to `root`.
const hover = ref(null)
// 'row' or 'column' while that grip's menu is open.
const menu = ref(null)
// The hovered cell element. Not reactive: `hover` holds what the template needs.
let cell = null
// The cell whose grip opened the menu.
let menuCell = null

// While a grip is pressed: the line being moved and, once the pointer has
// moved, where it would land.
const drag = ref(null)
// Set after a drag so the click that ends it does not open the menu.
let dragged = false
// Whether the pointer is over or near the table, and whether the keyboard
// focus is on a handle or the table menu: either keeps the handles shown.
let pointerNear = false
let focusNear = false

// The formatting menu would pop up over the selected line while dragging too.
watch([menu, drag], () => emit('menu-open', !!menu.value || !!drag.value))

const actions = computed(() =>
  !menu.value
    ? []
    : getTableActions(
        $i18n,
        menu.value,
        menu.value === 'row' ? hover.value.rowIndex : hover.value.colIndex
      )
)

const menuStyle = computed(() =>
  menu.value === 'row'
    ? {
        left: `${hover.value.table.left + 12}px`,
        top: `${hover.value.row.top + hover.value.row.height / 2 - 12}px`,
      }
    : {
        left: `${hover.value.col.left + hover.value.col.width / 2 - 12}px`,
        top: `${hover.value.table.top + 12}px`,
      }
)

useMenuInView(
  menuList,
  computed(() => (menu.value === 'row' ? rowGrip.value : columnGrip.value)),
  () => menu.value && menuStyle.value
)

// Where an element of the table is, without what's scrolled out of sight in a
// table wider than the page. Handles there would make the whole page scroll.
function visiblePart(element) {
  const { left, right, top, height } = element.getBoundingClientRect()
  const wrapper = element.closest('.tableWrapper')
  if (getComputedStyle(wrapper).overflowX === 'visible') {
    return { left, top, height, width: right - left }
  }
  const view = wrapper.getBoundingClientRect()
  const clamp = (x) => Math.min(Math.max(x, view.left), view.right)
  return { left: clamp(left), top, height, width: clamp(right) - clamp(left) }
}

function measure() {
  if (!cell?.isConnected || !root.value) {
    cell = null
    hover.value = null
    menu.value = null
    return
  }
  const base = root.value.getBoundingClientRect()
  const table = visiblePart(cell.closest('table'))
  const row = cell.parentElement.getBoundingClientRect()
  const col = visiblePart(cell)
  hover.value = {
    rowIndex: cell.parentElement.rowIndex,
    colIndex: cell.cellIndex,
    table: {
      left: table.left - base.left,
      top: table.top - base.top,
      width: table.width,
      height: table.height,
    },
    row: { top: row.top - base.top, height: row.height },
    col: { left: col.left - base.left, width: col.width },
  }
}

// Keeps the handles while the pointer is in the table, on a handle, or in the
// margin around the table where the handles sit.
function onMouseMove(event) {
  if (menu.value || drag.value) {
    return
  }
  // Database view blocks show their rows in a table too, but are not editable.
  const target = event.target.closest?.('td, th')
  if (
    target &&
    props.editor.view.dom.contains(target) &&
    !target.closest('.docs-database-view')
  ) {
    cell = target
    pointerNear = true
    measure()
    return
  }
  if (!cell || root.value.contains(event.target)) {
    return
  }
  const rect = cell.closest('table').getBoundingClientRect()
  const margin = 28
  const near =
    event.clientX > rect.left - margin &&
    event.clientX < rect.right + margin &&
    event.clientY > rect.top - margin &&
    event.clientY < rect.bottom + margin
  pointerNear = near
  if (!near && !focusNear) {
    cell = null
    hover.value = null
  }
}

function onMouseLeave() {
  pointerNear = false
  if (!menu.value && !drag.value && !focusNear) {
    cell = null
    hover.value = null
  }
}

// The cell the editor's cursor is in, for keyboard users.
function selectionCell() {
  const { state, view } = props.editor
  const $cell = state.selection.$anchorCell ?? cellAround(state.selection.$from)
  const element = $cell && view.nodeDOM($cell.pos)
  return element?.closest?.('td, th') === element &&
    !element.closest('.docs-database-view')
    ? element
    : null
}

// The handles show for the cursor's cell while the focus is on one of them.
function onFocusIn(event) {
  const target = event.target
  focusNear =
    root.value.contains(target) || !!target.closest?.('.docs-table-menu')
  if (focusNear && !cell?.isConnected) {
    cell = selectionCell()
    measure()
  } else if (!focusNear && !pointerNear && !menu.value && !drag.value) {
    cell = null
    hover.value = null
  }
}

// Escape closes the grip menu and returns to the editor.
function onKeyDown(event) {
  if (event.key === 'Escape' && menu.value) {
    event.preventDefault()
    event.stopPropagation()
    menu.value = null
    placeCursor(props.editor)
    props.editor.commands.focus()
  }
}

function onDocumentMouseDown(event) {
  if (menu.value && !root.value.contains(event.target)) {
    menu.value = null
  }
}

// Selects the whole row or column of `element`, like Notion does.
function selectLine(tr, element, type) {
  if (!element?.isConnected) {
    return false
  }
  const $cell = cellAround(
    tr.doc.resolve(props.editor.view.posAtDOM(element, 0))
  )
  if (!$cell) {
    return false
  }
  tr.setSelection(
    type === 'row'
      ? CellSelection.rowSelection($cell)
      : CellSelection.colSelection($cell)
  )
  return true
}

function onGripClick(type, event) {
  if (dragged) {
    dragged = false
    return
  }
  // A click without pointer comes from the keyboard.
  openMenu(type, event.detail === 0)
}

// The rows, or the cells of the first row, with their edges along the drag axis.
function lines(type) {
  const table = drag.value.cell.closest('table')
  const elements = type === 'row' ? [...table.rows] : [...table.rows[0].cells]
  return elements.map((element) => {
    const rect = element.getBoundingClientRect()
    return type === 'row'
      ? { start: rect.top, end: rect.bottom }
      : { start: rect.left, end: rect.right }
  })
}

function startDrag(type, event) {
  if (event.button !== 0) {
    return
  }
  // DOM indexes skip the columns or rows a merged cell spans, so they would
  // move the wrong line. Tables with merged cells keep the menu only.
  const span = type === 'row' ? 'rowSpan' : 'colSpan'
  const table = cell.closest('table')
  if ([...table.querySelectorAll('td, th')].some((c) => c[span] > 1)) {
    return
  }
  const from = type === 'row' ? cell.parentElement.rowIndex : cell.cellIndex
  dragged = false
  drag.value = { type, from, cell, x: event.clientX, y: event.clientY }
  document.addEventListener('mousemove', onDragMove)
  document.addEventListener('mouseup', onDragEnd)
}

function onDragMove(event) {
  const { type, from, x, y } = drag.value
  if (
    !drag.value.indicator &&
    Math.hypot(event.clientX - x, event.clientY - y) < 4
  ) {
    return
  }
  if (!drag.value.indicator) {
    menu.value = null
    // The move commands find the table through the selection, and the
    // highlight shows which line is moving.
    props.editor
      .chain()
      .focus()
      .command(({ tr }) => selectLine(tr, drag.value.cell, type))
      .run()
  }
  const edges = lines(type)
  const point = type === 'row' ? event.clientY : event.clientX
  // The gap the pointer is nearest to: 0 is before the first line.
  const gap = edges.filter((e) => (e.start + e.end) / 2 < point).length
  const base = root.value.getBoundingClientRect()
  const at = gap < edges.length ? edges[gap].start : edges[gap - 1].end
  const { table } = hover.value
  const inView = (x) =>
    Math.min(Math.max(x, table.left), table.left + table.width)
  drag.value = {
    ...drag.value,
    to: gap > from ? gap - 1 : gap,
    indicator:
      type === 'row'
        ? {
            left: `${table.left}px`,
            top: `${at - base.top - 1}px`,
            width: `${table.width}px`,
          }
        : {
            left: `${inView(at - base.left) - 1}px`,
            top: `${table.top}px`,
            height: `${table.height}px`,
          },
  }
}

function onDragEnd() {
  document.removeEventListener('mousemove', onDragMove)
  document.removeEventListener('mouseup', onDragEnd)
  const { type, from, to, cell: element, indicator } = drag.value
  drag.value = null
  if (!indicator) {
    return
  }
  dragged = true
  if (to !== from && element.isConnected) {
    const move = type === 'row' ? moveTableRow : moveTableColumn
    const pos = props.editor.view.posAtDOM(element, 0)
    props.editor
      .chain()
      .focus()
      .command(({ tr }) => selectLine(tr, element, type))
      .command(({ state, dispatch }) =>
        move({ from, to, pos })(state, dispatch)
      )
      .run()
  }
  placeCursor(props.editor)
}

// From the keyboard the focus goes to the first item instead of the editor,
// so the arrow keys move through the menu.
async function openMenu(type, keyboard = false) {
  if (menu.value === type) {
    menu.value = null
    return
  }
  menuCell = cell
  menu.value = type
  await nextTick()
  const chain = props.editor.chain()
  if (!keyboard) {
    chain.focus()
  }
  chain.command(({ tr }) => selectLine(tr, menuCell, type)).run()
  if (keyboard) {
    menuList.value?.querySelector('button')?.focus()
  }
}

// Adds a row at the bottom or a column at the right, then moves the cursor
// into it. Starting from the last cell of the last row (or first row) makes
// `goToNextCell` land in the new row (or column).
function addAtEnd(type) {
  const rows = cell.closest('table').rows
  const row = type === 'row' ? rows[rows.length - 1] : rows[0]
  const target = row.cells[row.cells.length - 1]
  const pos = props.editor.view.posAtDOM(target, 0)
  const chain = props.editor
    .chain()
    .focus()
    .command(({ tr }) => {
      tr.setSelection(TextSelection.near(tr.doc.resolve(pos)))
      return true
    })
  ;(type === 'row' ? chain.addRowAfter() : chain.addColumnAfter())
    .goToNextCell()
    .run()
}

// Collaboration rebuilds the selection as a text selection whenever it
// re-renders the document, so the open menu would lose its row or column.
function onTransaction({ transaction }) {
  if (
    menu.value &&
    transaction.getMeta('y-sync$') &&
    !(props.editor.state.selection instanceof CellSelection)
  ) {
    requestAnimationFrame(() => {
      if (menu.value) {
        props.editor
          .chain()
          .command(({ tr }) => selectLine(tr, menuCell, menu.value))
          .run()
      }
    })
  }
}

// Selects the line again first, in case the menu stayed open across a remote
// edit, so the action never applies to a single cell.
function run(action) {
  const type = menu.value
  runTableAction(props.editor, action, ({ tr }) =>
    selectLine(tr, menuCell, type)
  )
  menu.value = null
}

let body = null
onMounted(() => {
  // The page body, so the handles follow the pointer over the whole page.
  body = root.value.closest('.docs-page__body')
  body.addEventListener('mousemove', onMouseMove)
  body.addEventListener('mouseleave', onMouseLeave)
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('focusin', onFocusIn)
  document.addEventListener('keydown', onKeyDown, true)
  props.editor.on('update', measure)
  props.editor.on('transaction', onTransaction)
})

onBeforeUnmount(() => {
  body.removeEventListener('mousemove', onMouseMove)
  body.removeEventListener('mouseleave', onMouseLeave)
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('focusin', onFocusIn)
  document.removeEventListener('keydown', onKeyDown, true)
  document.removeEventListener('mousemove', onDragMove)
  document.removeEventListener('mouseup', onDragEnd)
  props.editor.off('update', measure)
  props.editor.off('transaction', onTransaction)
})
</script>
