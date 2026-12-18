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
      <div v-if="!editor.isEditable" class="docs-database-view__empty">
        {{ $t('docsDatabaseView.notChosen') }}
      </div>
      <div v-else-if="pickError" class="docs-database-view__empty">
        {{ pickError }}
      </div>
      <ul
        v-if="editor.isEditable && tables.length"
        class="docs-database-view__tables"
      >
        <li
          v-for="table in tables"
          :key="table.id"
          class="docs-database-view__table-option"
          @click="choose(table)"
        >
          <i class="iconoir-table"></i>
          <span>{{ table.databaseName }}</span>
          <i class="iconoir-nav-arrow-right"></i>
          <strong>{{ table.name }}</strong>
        </li>
      </ul>
      <div v-else-if="editor.isEditable" class="docs-database-view__empty">
        {{ $t('docsDatabaseView.noTables') }}
      </div>
    </div>
    <template v-else>
      <div class="docs-database-view__header">
        <i class="iconoir-database"></i>
        <span class="docs-database-view__name">{{ currentTable?.name }}</span>
        <span class="docs-database-view__separator">/</span>
        <div ref="switcher" class="docs-database-view__switcher">
          <button
            v-if="editor.isEditable && views.length"
            class="docs-database-view__view"
            :class="{ 'docs-database-view__view--open': viewMenuOpen }"
            @click="viewMenuOpen = !viewMenuOpen"
          >
            <i class="iconoir-view-grid"></i>
            {{ viewName || $t('docsDatabaseView.chooseView') }}
            <i class="iconoir-nav-arrow-down"></i>
          </button>
          <span v-else class="docs-database-view__view-name">
            {{ viewName }}
          </span>
          <ul
            v-if="viewMenuOpen"
            class="docs-slash-menu docs-database-view__views"
          >
            <li
              v-for="view in views"
              :key="view.id"
              class="docs-slash-menu__item"
              :class="{
                'docs-slash-menu__item--selected':
                  view.id === node.attrs.viewId,
              }"
              @click="chooseView(view)"
            >
              <i class="docs-slash-menu__icon iconoir-view-grid"></i>
              {{ view.name }}
            </li>
          </ul>
        </div>
        <nuxt-link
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
          <i class="iconoir-arrow-up-right"></i>
        </nuxt-link>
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
          {{ $t('docsDatabaseView.rowCount', { count }, count) }}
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

const { $client, $registry, $store, $hasPermission, $i18n } = useNuxtApp()
// Shown in the block, so the reader sees a sample, not the whole table.
const ROW_LIMIT = 50

const loading = ref(false)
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
const switcher = ref(null)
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
  viewMenuOpen.value = false
  if (view.id !== props.node.attrs.viewId) {
    props.updateAttributes({ viewId: view.id })
  }
}

function onDocumentMouseDown(event) {
  if (viewMenuOpen.value && !switcher.value?.contains(event.target)) {
    viewMenuOpen.value = false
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
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('mousedown', onPageMouseDown)
  if (props.node.attrs.tableId) loadViews()
  load()
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('mousedown', onPageMouseDown)
})
watch(() => props.node.attrs.tableId, loadViews)
watch(() => props.node.attrs.viewId, load)
</script>
