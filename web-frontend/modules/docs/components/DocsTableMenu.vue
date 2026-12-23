<template>
  <BubbleMenu
    class="docs-table-menu"
    :editor="editor"
    plugin-key="docsTableMenu"
    :should-show="({ editor: e }) => e.isEditable && e.isActive('table')"
    :options="{ placement: 'top-end', offset: 6, strategy: 'absolute' }"
    :get-referenced-virtual-element="getTableElement"
    :update-delay="0"
  >
    <button
      ref="handle"
      v-tooltip="$t('docsTableMenu.options')"
      type="button"
      class="docs-table-menu__handle"
      :class="{ 'docs-table-menu__handle--open': open }"
      :aria-label="$t('docsTableMenu.options')"
      aria-haspopup="menu"
      :aria-expanded="open"
      @mousedown.prevent
      @click="toggle"
    >
      <i class="iconoir-more-horiz" aria-hidden="true"></i>
    </button>
    <div
      v-if="open"
      ref="list"
      role="menu"
      class="docs-slash-menu docs-table-menu__list"
      :aria-label="$t('docsTableMenu.options')"
      @keydown="onMenuKeyDown"
    >
      <template v-if="!picking">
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
        <button
          v-if="canConvert"
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          @mousedown.prevent
          @click="pickDatabase"
        >
          <i
            class="docs-slash-menu__icon iconoir-database"
            aria-hidden="true"
          ></i>
          {{ $t('docsTableMenu.convert') }}
        </button>
      </template>
      <template v-else>
        <div class="docs-table-menu__heading">
          {{ $t('docsTableMenu.convertTo') }}
        </div>
        <button
          v-for="database in databases"
          :key="database.id"
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          :disabled="converting"
          @mousedown.prevent
          @click="convert(database)"
        >
          <i
            class="docs-slash-menu__icon iconoir-database"
            aria-hidden="true"
          ></i>
          {{ database.name }}
        </button>
        <button
          v-if="canCreateDatabase"
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          :disabled="converting"
          @mousedown.prevent
          @click="convert(null)"
        >
          <i class="docs-slash-menu__icon iconoir-plus" aria-hidden="true"></i>
          {{ $t('docsTableMenu.newDatabase') }}
        </button>
      </template>
    </div>
  </BubbleMenu>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useNuxtApp } from '#imports'
import { BubbleMenu } from '@tiptap/vue-3/menus'

import { notifyIf } from '@baserow/modules/core/utils/error'
import { convertTableToDatabase } from '@baserow/modules/docs/editor/convertTable'
import {
  getTableActions,
  onMenuKeyDown,
  runTableAction,
} from '@baserow/modules/docs/editor/tableActions'
import { hasLostFocus, useMenuInView } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  editor: { type: Object, required: true },
  // Where a table turned into a Baserow table goes. Without it, tables can't
  // be converted.
  workspaceId: { type: Number, default: null },
})

const { $i18n, $store, $client, $hasPermission } = useNuxtApp()
const open = ref(false)
// Choosing the database a table is turned into.
const picking = ref(false)
const converting = ref(false)
const handle = ref(null)
const list = ref(null)
useMenuInView(list, handle, () => picking.value)

const actions = computed(() => getTableActions($i18n, 'table'))

const workspace = computed(() =>
  props.workspaceId ? $store.getters['workspace/get'](props.workspaceId) : null
)
const databases = computed(() =>
  workspace.value
    ? $store.getters['application/getAllOfWorkspace'](workspace.value).filter(
        (application) =>
          application.type === 'database' &&
          $hasPermission(
            'database.create_table',
            application,
            workspace.value.id
          )
      )
    : []
)
const canCreateDatabase = computed(
  () =>
    !!workspace.value &&
    $hasPermission(
      'workspace.create_application',
      workspace.value,
      workspace.value.id
    )
)
const canConvert = computed(
  () => databases.value.length > 0 || canCreateDatabase.value
)

// Moving the cursor closes the open menu, so it never shows for another table.
const close = () => {
  open.value = false
  picking.value = false
}

// The position of the table the cursor is in.
function tablePos() {
  const { $from } = props.editor.state.selection
  for (let depth = $from.depth; depth > 0; depth--) {
    if ($from.node(depth).type.name === 'table') return $from.before(depth)
  }
  return null
}

/**
 * Turns the table into a Baserow table, in `database` or in a new database,
 * and shows it in the page with a database view block.
 */
async function convert(database) {
  const pos = tablePos()
  if (pos === null) return
  converting.value = true
  let target = database
  try {
    target ??= await $store.dispatch('application/create', {
      type: 'database',
      workspace: workspace.value,
      values: { name: $i18n.t('docsTableMenu.databaseName') },
      initWithData: false,
    })
    const { table, replaced } = await convertTableToDatabase({
      editor: props.editor,
      client: $client,
      store: $store,
      i18n: $i18n,
      database: target,
      pos,
    })
    if (!replaced) {
      $store.dispatch('toast/info', {
        title: $i18n.t('docsTableMenu.tableChanged', {
          name: table.name,
          database: target.name,
        }),
      })
    }
    close()
    await nextTick()
    // The page may have been left meanwhile.
    if (!replaced && hasLostFocus() && !props.editor.isDestroyed) {
      props.editor.commands.focus()
    }
  } catch (error) {
    // A new database the table couldn't be added to would stay empty.
    if (!database && target?.tables?.length === 0) {
      await $store.dispatch('application/delete', target).catch(() => {})
    }
    notifyIf(error, 'table')
  } finally {
    converting.value = false
  }
  // The buttons were disabled meanwhile, which drops their focus.
  await nextTick()
  if (open.value && hasLostFocus()) {
    list.value?.querySelector('button')?.focus()
  }
}

// Opened with the keyboard (a click without pointer), focus goes to the first
// item so the arrow keys work.
async function toggle(event) {
  open.value = !open.value
  picking.value = false
  if (open.value && event.detail === 0) {
    await nextTick()
    list.value?.querySelector('button')?.focus()
  }
}

async function pickDatabase(event) {
  picking.value = true
  if (event.detail === 0) {
    await nextTick()
    list.value?.querySelector('button')?.focus()
  }
}

function run(action) {
  runTableAction(props.editor, action)
  open.value = false
}

// Escape closes the menu and returns to the editor.
function onKeyDown(event) {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close()
    props.editor.commands.focus()
  }
}

onMounted(() => {
  props.editor.on('selectionUpdate', close)
  // Capturing runs before the editor's own Tab handling.
  document.addEventListener('keydown', onKeyDown, true)
})
onBeforeUnmount(() => {
  props.editor.off('selectionUpdate', close)
  document.removeEventListener('keydown', onKeyDown, true)
})

// Anchors the menu to the table the cursor is in, not to the cursor, so it
// stays put while typing in cells.
function getTableElement() {
  return {
    getBoundingClientRect: () => {
      const { view, state, isDestroyed } = props.editor
      if (isDestroyed) {
        return new DOMRect()
      }
      const { node } = view.domAtPos(state.selection.from)
      const element = node.nodeType === 1 ? node : node.parentElement
      const table = element?.closest('table')
      return table ? table.getBoundingClientRect() : new DOMRect()
    },
  }
}
</script>
