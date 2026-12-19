<template>
  <NodeViewWrapper
    class="docs-database-view"
    :class="{ 'docs-database-view--selected': selected }"
    contenteditable="false"
  >
    <div v-if="!node.attrs.viewId" class="docs-database-view__picker">
      <div class="docs-database-view__picker-title">
        <i class="iconoir-database"></i>
        {{ $t('docsDatabaseView.choose') }}
      </div>
      <div v-if="!editable" class="docs-database-view__empty">
        {{ $t('docsDatabaseView.notChosen') }}
      </div>
      <div v-else-if="pickError" class="docs-database-view__empty">
        {{ pickError }}
      </div>
      <template v-if="editable && tables.length">
        <Button
          ref="tableOpener"
          type="secondary"
          icon="iconoir-table"
          append-icon="iconoir-nav-arrow-down"
          class="docs-database-view__table-button"
          :active="tableMenuOpen"
          @click="toggleMenu('table')"
        >
          {{ $t('docsDatabaseView.chooseTable') }}
        </Button>
        <Context
          ref="tableContext"
          class="docs-database-view__menu"
          max-height-if-outside-viewport
          :horizontal-viewport-margin="8"
          @shown="tableMenuOpen = true"
          @hidden="tableMenuOpen = false"
          @keydown.tab="onMenuTab('table', $event)"
        >
          <MenuList
            ref="tableMenu"
            :items="tableItems"
            searchable
            :search-placeholder="$t('docsDatabaseView.searchTables')"
            :empty-text="$t('docsDatabaseView.noTablesFound')"
            @select="(item) => choose(item.table)"
            @close="closeMenu('table')"
          />
        </Context>
      </template>
      <div v-else-if="editable" class="docs-database-view__empty">
        {{ $t('docsDatabaseView.noTables') }}
      </div>
    </div>
    <template v-else>
      <div class="docs-database-view__header">
        <i class="docs-database-view__icon iconoir-database"></i>
        <span class="docs-database-view__name">{{ currentTable?.name }}</span>
        <span class="docs-database-view__separator">/</span>
        <div class="docs-database-view__switcher">
          <Button
            v-if="editable && views.length"
            ref="viewOpener"
            type="secondary"
            size="small"
            append-icon="iconoir-nav-arrow-down"
            class="docs-database-view__view"
            :active="viewMenuOpen"
            @click="toggleMenu('view')"
          >
            <span class="docs-database-view__view-label">
              {{ viewName || $t('docsDatabaseView.chooseView') }}
            </span>
          </Button>
          <span v-else class="docs-database-view__view-name">
            {{ viewName }}
          </span>
          <Context
            ref="viewContext"
            class="docs-database-view__menu"
            max-height-if-outside-viewport
            :horizontal-viewport-margin="8"
            @shown="viewMenuOpen = true"
            @hidden="viewMenuOpen = false"
            @keydown.tab="onMenuTab('view', $event)"
          >
            <MenuList
              ref="viewMenu"
              :items="viewItems"
              :model-value="node.attrs.viewId"
              @select="(item) => chooseView(item.view)"
              @close="closeMenu('view')"
            />
          </Context>
        </div>
        <Button
          tag="nuxt-link"
          type="secondary"
          size="small"
          append-icon="iconoir-arrow-up-right"
          class="docs-database-view__open"
          :to="{
            name: 'database-table',
            params: {
              databaseId: node.attrs.databaseId,
              tableId: node.attrs.tableId,
              viewId: node.attrs.viewId,
            },
          }"
        >
          {{ $t('docsDatabaseView.open') }}
        </Button>
      </div>
      <div
        v-if="loading && !fields.length"
        class="loading docs-database-view__loading"
      ></div>
      <div v-else-if="failed" class="docs-database-view__empty">
        {{ $t('docsDatabaseView.unavailable') }}
      </div>
      <div
        v-else
        class="docs-database-view__scroll"
        @mousedown="onRowsMouseDown"
      >
        <table class="docs-database-view__grid">
          <thead>
            <tr>
              <th v-for="field in fields" :key="field.id">
                <i :class="fieldIcon(field)"></i>
                {{ field.name }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id">
              <td
                v-for="field in fields"
                :key="field.id"
                :class="{
                  'docs-database-view__cell--editable': canEdit(field),
                  'docs-database-view__cell--editing': isEditing(row, field),
                }"
                @click="startEditing(row, field, $event.currentTarget)"
              >
                <component
                  :is="editComponent(field)"
                  v-if="isEditing(row, field)"
                  :workspace-id="extension.options.workspaceId"
                  :field="field"
                  :value="row[`field_${field.id}`]"
                  :row="row"
                  :all-fields-in-table="allFields"
                  :read-only="false"
                  @update="(value, old) => saveCell(row, field, value, old)"
                  @keydown.esc="editing = null"
                />
                <template v-else>{{ cellText(field, row) }}</template>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="docs-database-view__footer">
          <span v-if="rows.length < count">
            {{
              $t('docsDatabaseView.rowCountPartial', {
                loaded: rows.length,
                count,
              })
            }}
          </span>
          <span v-else>
            {{ $t('docsDatabaseView.rowCount', { count }, count) }}
          </span>
          <Button
            v-if="rows.length < count"
            type="secondary"
            size="small"
            :loading="loadingMore"
            @click="loadMore"
          >
            {{ $t('docsDatabaseView.loadMore') }}
          </Button>
        </div>
      </div>
    </template>
  </NodeViewWrapper>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useNuxtApp } from '#imports'
import { NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'
import { notifyIf } from '@baserow/modules/core/utils/error'
import Button from '@baserow/modules/core/components/Button'
import Context from '@baserow/modules/core/components/Context'
import MenuList from '@baserow/modules/core/components/MenuList'
import RowService from '@baserow/modules/database/services/row'
import { populateField } from '@baserow/modules/database/store/field'
import ViewService from '@baserow/modules/database/services/view'
import FieldService from '@baserow/modules/database/services/field'
import GridService from '@baserow/modules/database/services/view/grid'
import {
  filterVisibleFieldsFunction,
  sortFieldsByOrderAndIdFunction,
} from '@baserow/modules/database/utils/view'

const props = defineProps(nodeViewProps)

const {
  $client,
  $registry,
  $store,
  $hasPermission,
  $i18n,
  $realtime,
  $router,
} = useNuxtApp()
// Rows fetched at a time; the reader loads more from the footer.
const ROW_LIMIT = 50

// `isEditable` isn't reactive. The page turns read-only after a refused save,
// and `setEditable` emits `update`, so the pickers follow it from there.
const editable = ref(props.editor.isEditable)
function syncEditable() {
  editable.value = props.editor.isEditable
}

const loading = ref(false)
const loadingMore = ref(false)
const failed = ref(false)
const fields = ref([])
// Every field of the table, which some field editors need, such as formulas.
const allFields = ref([])
// The cell being edited, as `{ rowId, fieldId }`.
const editing = ref(null)
const rows = ref([])
const count = ref(0)
// The table's grid views, which the block can switch between.
const views = ref([])
const viewMenuOpen = ref(false)
const viewOpener = ref(null)
const viewContext = ref(null)
const viewMenu = ref(null)
const tableMenuOpen = ref(false)
const tableOpener = ref(null)
const tableContext = ref(null)
const tableMenu = ref(null)
const viewName = computed(
  () => views.value.find((v) => v.id === props.node.attrs.viewId)?.name ?? ''
)

// Every table the user can see in the workspace of the page.
const tables = computed(() => {
  const workspace = $store.getters['workspace/get'](
    props.extension.options.workspaceId
  )
  if (!workspace) return []
  return $store.getters['application/getAllOfWorkspace'](workspace)
    .filter((application) => application.type === 'database')
    .flatMap((database) =>
      database.tables.map((table) => ({
        ...table,
        databaseId: database.id,
        databaseName: database.name,
      }))
    )
})

const tableItems = computed(() =>
  tables.value.map((table) => ({
    id: table.id,
    label: table.name,
    description: table.databaseName,
    aliases: table.databaseName,
    icon: 'iconoir-table',
    table,
  }))
)

const viewItems = computed(() =>
  views.value.map((view) => ({
    id: view.id,
    value: view.id,
    label: view.name,
    icon: 'iconoir-view-grid',
    view,
  }))
)

// Opens a menu under its button and moves the focus into it, so it can be
// used with the keyboard. The menu is rendered at the end of the page, so
// tabbing from the button would not reach it.
const menus = {
  table: { opener: tableOpener, context: tableContext, list: tableMenu },
  view: { opener: viewOpener, context: viewContext, list: viewMenu },
}

async function toggleMenu(name) {
  const { opener, context, list } = menus[name]
  if (context.value.isOpen()) {
    context.value.hide()
    return
  }
  // The list only renders once the menu has been opened.
  await context.value.show(opener.value.$el, 'bottom', 'left', 4)
  list.value?.reset()
  list.value?.focus()
}

// Escape closes the menu and gives the focus back to its button.
function closeMenu(name) {
  const { opener, context } = menus[name]
  context.value.hide()
  opener.value?.$el.focus()
}

// Tabbing out of either end of a menu closes it and continues from its button,
// as if the menu came right after the button on the page.
function onMenuTab(name, event) {
  const focusable = [
    ...event.currentTarget.querySelectorAll('input, button:not([disabled])'),
  ]
  const edge = event.shiftKey ? focusable[0] : focusable.at(-1)
  if (document.activeElement === edge) closeMenu(name)
}

const currentTable = computed(() =>
  tables.value.find((t) => t.id === props.node.attrs.tableId)
)

function fetchGridViews(tableId) {
  return ViewService($client).fetchAll(
    tableId,
    false,
    false,
    false,
    false,
    false,
    null,
    'grid'
  )
}

// Starts with the table's first grid view; the header lets editors pick
// another. The view's filters, sorts and hidden fields decide what shows.
const pickError = ref('')

async function choose(table) {
  tableContext.value?.hide()
  pickError.value = ''
  let data
  try {
    ;({ data } = await fetchGridViews(table.id))
  } catch (error) {
    notifyIf(error, 'view')
    return
  }
  if (!data.length) {
    pickError.value = $i18n.t('docsDatabaseView.noGridViews', {
      table: table.name,
    })
    return
  }
  props.updateAttributes({
    databaseId: table.databaseId,
    tableId: table.id,
    viewId: data[0].id,
  })
}

function chooseView(view) {
  viewContext.value?.hide()
  if (view.id !== props.node.attrs.viewId) {
    props.updateAttributes({ viewId: view.id })
  }
}

async function loadViews() {
  try {
    const { data } = await fetchGridViews(props.node.attrs.tableId)
    views.value = data
  } catch {
    views.value = []
  }
}

// Increases with every load, so a slow response for a view the reader has
// already left doesn't replace the rows of the view they picked.
let loadId = 0

async function load() {
  const { tableId, viewId } = props.node.attrs
  if (!viewId) return
  const id = ++loadId
  // Keeps the current rows on screen while another view loads, so the page
  // does not jump.
  loading.value = true
  failed.value = false
  try {
    const [{ data: tableFields }, { data: page }] = await Promise.all([
      FieldService($client).fetchAll(tableId, viewId),
      GridService($client).fetchRows({
        gridId: viewId,
        limit: ROW_LIMIT,
        includeFieldOptions: true,
        includeRowMetadata: false,
      }),
    ])
    if (id !== loadId) return
    const options = page.field_options
    allFields.value = tableFields.map((f) => populateField(f, $registry))
    fields.value = allFields.value
      .filter(filterVisibleFieldsFunction(options))
      .sort(sortFieldsByOrderAndIdFunction(options, true))
    rows.value = page.results
    count.value = page.count
  } catch {
    if (id !== loadId) return
    fields.value = []
    failed.value = true
  } finally {
    if (id === loadId) loading.value = false
  }
}

// Fetches the next page of rows of the view and adds it below the rows on
// screen.
async function loadMore() {
  if (loadingMore.value) return
  const id = loadId
  loadingMore.value = true
  try {
    const { data: page } = await GridService($client).fetchRows({
      gridId: props.node.attrs.viewId,
      offset: rows.value.length,
      limit: ROW_LIMIT,
      includeRowMetadata: false,
    })
    if (id !== loadId) return
    // Rows added or removed since the first page can shift the pages, so a
    // row already on screen is not shown twice.
    const shown = new Set(rows.value.map((row) => row.id))
    const added = page.results.filter((row) => !shown.has(row.id))
    if (page.results.length && !added.length) {
      // Only rows already shown came back, so the pages moved: start over.
      loadingMore.value = false
      await load()
      return
    }
    rows.value.push(...added)
    count.value = page.count
  } catch (error) {
    notifyIf(error, 'row')
  } finally {
    loadingMore.value = false
  }
}

// Changes from other people come in as realtime events of the table. Rather
// than working out whether a row matches the view's filters and where its
// sorts put it, the rows on screen are fetched again, a short while after the
// last event so a burst of changes is one fetch.
const REFRESH_DELAY = 300
let refreshTimeout = null
let refreshing = false
let refreshAgain = false
let refreshFields = false

function scheduleRefresh({ fields: fieldsChanged }) {
  refreshFields ||= fieldsChanged
  clearTimeout(refreshTimeout)
  refreshTimeout = setTimeout(refresh, REFRESH_DELAY)
}

async function refresh() {
  refreshTimeout = null
  if (refreshing) {
    refreshAgain = true
    return
  }
  const { tableId, viewId } = props.node.attrs
  if (!viewId || failed.value) return
  const withFields = refreshFields
  refreshFields = false
  refreshing = true
  const id = loadId
  // At least a page, so a row added to a short view shows up. The API caps a
  // page, so the rows on screen are fetched a page at a time.
  const shown = Math.max(rows.value.length, ROW_LIMIT)
  const offsets = []
  for (let offset = 0; offset < shown; offset += ROW_LIMIT) {
    offsets.push(offset)
  }
  try {
    const [fieldsResponse, ...pages] = await Promise.all([
      withFields ? FieldService($client).fetchAll(tableId, viewId) : null,
      ...offsets.map((offset) =>
        GridService($client).fetchRows({
          gridId: viewId,
          offset,
          limit: ROW_LIMIT,
          includeFieldOptions: withFields && offset === 0,
          includeRowMetadata: false,
        })
      ),
    ])
    if (id !== loadId) return
    if (withFields) {
      const options = pages[0].data.field_options
      allFields.value = fieldsResponse.data.map((f) =>
        populateField(f, $registry)
      )
      fields.value = allFields.value
        .filter(filterVisibleFieldsFunction(options))
        .sort(sortFieldsByOrderAndIdFunction(options, true))
    }
    // Keeps the row objects on screen, and the value of a cell being edited,
    // so an open editor isn't reset under the reader.
    const current = new Map(rows.value.map((row) => [row.id, row]))
    const seen = new Set()
    const fresh = pages
      .flatMap(({ data }) => data.results)
      .filter((row) => !seen.has(row.id) && seen.add(row.id))
      .map((row) => {
        const old = current.get(row.id)
        if (!old) return row
        const values = { ...row }
        if (editing.value?.rowId === row.id) {
          delete values[`field_${editing.value.fieldId}`]
        }
        return Object.assign(old, values)
      })
    // Rows loaded with "Load more" while this was fetching stay.
    fresh.push(...rows.value.slice(shown).filter((row) => !seen.has(row.id)))
    if (!fresh.some((row) => row.id === editing.value?.rowId)) {
      editing.value = null
    }
    rows.value = fresh
    count.value = pages[0].data.count
  } catch {
    // The next change or a reload tries again.
  } finally {
    refreshing = false
    if (refreshAgain) {
      refreshAgain = false
      refresh()
    }
  }
}

// `$realtime` doesn't send the events of a change back to the tab that made
// it, so the blocks in this tab are told directly.
function notifyOtherBlocks() {
  notifyTable(
    Number(props.node.attrs.tableId),
    { fields: false },
    scheduleRefresh
  )
}

let stopListening = null

function listen() {
  stopListening?.()
  stopListening = null
  const tableId = Number(props.node.attrs.tableId)
  if (tableId) {
    stopListening = listenToTable($realtime, $router, tableId, scheduleRefresh)
  }
}

// Rows are edited with the reader's own database permissions, the same ones
// the grid view uses, whether or not they can edit the page.
const canUpdateRows = computed(() => {
  const workspaceId = props.extension.options.workspaceId
  const view = views.value.find((v) => v.id === props.node.attrs.viewId)
  return (
    (!!currentTable.value &&
      $hasPermission(
        'database.table.update_row',
        currentTable.value,
        workspaceId
      )) ||
    (!!view &&
      $hasPermission('database.table.view.update_row', view, workspaceId))
  )
})

function canEdit(field) {
  return (
    canUpdateRows.value &&
    $registry.get('field', field.type).canWriteFieldValues(field)
  )
}

function isEditing(row, field) {
  return editing.value?.rowId === row.id && editing.value?.fieldId === field.id
}

function editComponent(field) {
  return $registry.get('field', field.type).getRowEditFieldComponent(field)
}

// Opens the field's editor in the cell and puts the cursor in it, so the
// user can type straight away.
async function startEditing(row, field, cell) {
  if (!canEdit(field)) {
    editing.value = null
  } else if (!isEditing(row, field)) {
    editing.value = { rowId: row.id, fieldId: field.id }
    await nextTick()
    cell
      .querySelector('input, textarea')
      // The cell is already on screen; scrolling would move the page under
      // the pointer.
      ?.focus({ preventScroll: true })
  }
}

// Shows the new value right away and puts the old one back if saving fails.
async function saveCell(row, field, value, oldValue) {
  const key = `field_${field.id}`
  const fieldType = $registry.get('field', field.type)
  row[key] = value
  try {
    const { data } = await RowService($client).update(
      props.node.attrs.tableId,
      row.id,
      { [key]: fieldType.prepareValueForUpdate(field, value) },
      props.node.attrs.viewId
    )
    Object.assign(row, data)
    notifyOtherBlocks()
  } catch (error) {
    row[key] = oldValue
    notifyIf(error, 'row')
  }
}

// Without this, pressing on a row focuses the page's editor, which puts its
// cursor at the top of the page and scrolls there. The cell being edited
// keeps the default, so its input still works.
function onRowsMouseDown(event) {
  if (!event.target.closest('.docs-database-view__cell--editing')) {
    event.preventDefault()
  }
}

// Clicking anywhere else on the page stops editing. Field editors open their
// dropdowns outside the page, so clicks there keep the cell open. Clicks on
// other cells switch on click instead: closing on press would resize the
// column under the pointer, and the click would miss the cell.
function onPageMouseDown(event) {
  if (
    editing.value &&
    event.target.closest('.docs-page') &&
    !event.target.closest('.docs-database-view__grid td')
  ) {
    editing.value = null
  }
}

function fieldIcon(field) {
  return $registry.get('field', field.type).getIconClass()
}

function cellText(field, row) {
  const value = row[`field_${field.id}`]
  if (value === null || value === undefined) return ''
  return $registry.get('field', field.type).toHumanReadableString(field, value)
}

onMounted(() => {
  document.addEventListener('mousedown', onPageMouseDown)
  props.editor.on('update', syncEditable)
  if (props.node.attrs.tableId) loadViews()
  load()
  listen()
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onPageMouseDown)
  props.editor.off('update', syncEditable)
  clearTimeout(refreshTimeout)
  stopListening?.()
  stopListening = null
})
watch(
  () => props.node.attrs.tableId,
  () => {
    loadViews()
    listen()
  }
)
watch(() => props.node.attrs.viewId, load)
</script>

<script>
// Shared by every database view block, so several blocks on the same table
// share one realtime subscription.

// The table ids of row and field events, which tell the blocks to refresh.
const TABLE_EVENTS = {
  rows_created: (data) => data.table_id,
  rows_updated: (data) => data.table_id,
  rows_deleted: (data) => data.table_id,
  row_orders_recalculated: (data) => data.table_id,
  field_created: (data) => data.field?.table_id,
  field_updated: (data) => data.field?.table_id,
  field_restored: (data) => data.field?.table_id,
  field_deleted: (data) => data.table_id,
}
const FIELD_EVENTS = new Set([
  'field_created',
  'field_updated',
  'field_restored',
  'field_deleted',
])

// Table id to the refresh callbacks of the blocks showing it.
const tableListeners = new Map()
// Tables whose `table` page the blocks subscribed to themselves. When the
// page was already subscribed, by the grid, it's left to the grid.
const ownedTables = new Set()
// The realtime handlers the events were registered with; they can't be
// unregistered, so it's done once.
const registeredHandlers = new WeakSet()

function registerTableEvents(realtime) {
  if (registeredHandlers.has(realtime)) return
  registeredHandlers.add(realtime)
  for (const [type, getTableId] of Object.entries(TABLE_EVENTS)) {
    realtime.registerEvent(type, (context, data) =>
      notifyTable(getTableId(data), { fields: FIELD_EVENTS.has(type) })
    )
  }
}

function notifyTable(tableId, change, except = null) {
  for (const listener of tableListeners.get(tableId) ?? []) {
    if (listener !== except) listener(change)
  }
}

function tablePageSubscribed(realtime, tableId) {
  return realtime.pages.some(
    ({ page, parameters }) =>
      page === 'table' &&
      Object.keys(parameters ?? {}).length === 1 &&
      parameters.table_id === tableId
  )
}

/**
 * Calls `listener` when rows or fields of the table change, and returns the
 * function that stops it. `$realtime.unsubscribe` drops the page for every
 * subscriber, so the page is only dropped when the blocks subscribed to it,
 * the last block on the table goes, and the reader isn't moving to the
 * table's grid, which subscribes to the same page before the block unmounts.
 */
function listenToTable(realtime, router, tableId, listener) {
  registerTableEvents(realtime)
  let listeners = tableListeners.get(tableId)
  if (!listeners) {
    listeners = new Set()
    tableListeners.set(tableId, listeners)
    if (!tablePageSubscribed(realtime, tableId)) {
      realtime.subscribe('table', { table_id: tableId })
      ownedTables.add(tableId)
    }
  }
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
    if (listeners.size || tableListeners.get(tableId) !== listeners) return
    tableListeners.delete(tableId)
    if (!ownedTables.delete(tableId)) return
    const unsubscribe = () => {
      // A block that mounted since has subscribed again.
      if (!tableListeners.has(tableId)) {
        realtime.unsubscribe('table', { table_id: tableId })
      }
    }
    if (!isTableRoute(router.currentRoute.value, tableId)) {
      unsubscribe()
      return
    }
    // The grid unsubscribes when the reader leaves it; this covers a grid
    // that never mounted, such as one that redirected away.
    const stop = router.afterEach((to) => {
      if (isTableRoute(to, tableId)) return
      stop()
      unsubscribe()
    })
  }
}

function isTableRoute(route, tableId) {
  return (
    String(route.name ?? '').startsWith('database-table') &&
    Number(route.params.tableId) === tableId
  )
}
</script>
