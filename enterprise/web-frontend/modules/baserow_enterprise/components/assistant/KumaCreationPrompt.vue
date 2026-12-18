<template>
  <KumaInlinePrompt
    standalone
    can-chat
    use-saved-chat
    :workspace="workspace"
    :title="title"
    :placeholder="t('kumaCreation.' + kind + 'Placeholder')"
    :submit-label="t('kumaCreation.submit')"
    :suggestions="suggestions"
    @chat="openChat($event, false)"
    @submit="openChat($event, true)"
    @dismissed="$emit('dismissed')"
  />
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useStore } from 'vuex'
import { useI18n } from 'vue-i18n'
import sampleSize from 'lodash/sampleSize'
import uniq from 'lodash/uniq'
import { SIDEBAR_TYPES } from '@baserow/modules/core/utils/constants'
import TemplateService from '@baserow/modules/core/services/template'
import FieldService from '@baserow/modules/database/services/field'
import {
  applicationSuggestions,
  pickSuggestionTable,
  viewSuggestions,
} from '@baserow/modules/database/utils/fieldSuggestions'
import KumaInlinePrompt from '@baserow_enterprise/components/assistant/KumaInlinePrompt'

const props = defineProps({
  kind: { type: String, required: true },
  workspace: { type: Object, required: true },
  database: { type: Object, default: null },
  table: { type: Object, default: null },
  fields: { type: Array, default: () => [] },
})
const emit = defineEmits(['dismissed', 'handoff'])
const { $bus, $client, $registry, $hasPermission } = useNuxtApp()
const store = useStore()
const router = useRouter()
const route = useRoute()
const { t, tm, rt } = useI18n()
const contextual = ref(null)
onMounted(async () => {
  if (props.kind === 'view' || props.kind === 'table') return
  try {
    contextual.value =
      props.kind === 'database'
        ? await templateSuggestions()
        : await workspaceSuggestions()
  } catch (error) {
    if (!error.handler) throw error
    error.handler.handled()
    contextual.value = []
  }
})

async function templateSuggestions() {
  const { data } = await TemplateService($client).fetchAll()
  const names = data
    .flatMap(({ templates }) => templates)
    .filter((template) => template.open_application === null && template.name)
    .map((template) => template.name)
  return sampleSize(uniq(names), 3).map((name) =>
    t('fieldSuggestions.templateDatabase', { name })
  )
}

async function workspaceSuggestions() {
  const { workspace, kind } = props
  const table = pickSuggestionTable(
    store.getters['application/getAllOfWorkspace'](workspace),
    store.getters['table/getSelectedId'],
    (table) =>
      $hasPermission('database.table.read', table, workspace.id) &&
      $hasPermission('database.table.list_rows', table, workspace.id) &&
      $hasPermission('database.table.list_fields', table, workspace.id)
  )
  if (!table) return []

  // Loading through the field store would replace the open table's fields.
  const fields = store.getters['field/isLoadedForTable'](table.id)
    ? store.getters['field/getAll']
    : (await FieldService($client).fetchAll(table.id)).data
  return applicationSuggestions(
    kind,
    table,
    fields,
    $registry.getAll('viewFilter'),
    t
  )
}

const title = computed(() =>
  t('kumaCreation.' + props.kind, {
    name: (props.table || props.database)?.name,
  })
)
const suggestions = computed(() => {
  if (props.kind === 'view') {
    return viewSuggestions(
      props.table,
      props.fields,
      $registry.getAll('view'),
      props.workspace.id,
      $registry.getAll('viewFilter'),
      t
    )
  }
  if (props.kind === 'table') {
    const examples = sampleSize(
      ['taskTable', 'contactTable', 'expenseTable'],
      3
    ).map((key) => t('fieldSuggestions.' + key))
    const [existing] = sampleSize(
      props.database.tables?.filter((table) => !table.trashed),
      1
    )
    if (existing)
      examples.unshift(
        t('fieldSuggestions.linkedTable', { table: existing.name })
      )
    return examples.slice(0, 3)
  }
  if (!contextual.value) return []
  const remaining = 3 - contextual.value.length
  const generic =
    props.kind === 'database'
      ? sampleSize(
          ['projectTracker', 'eventPlanning', 'bookCatalog'],
          remaining
        ).map((key) => t('fieldSuggestions.' + key))
      : sampleSize(
          tm('kumaCreation.' + props.kind + 'Examples'),
          remaining
        ).map((example) => rt(example))
  return [...contextual.value, ...generic]
})

async function openChat(text, send) {
  const parent = props.table || props.database
  const prefix = parent
    ? t('kumaCreation.target', { title: title.value, id: parent.id })
    : title.value
  const request = (message) =>
    [prefix, message.trim()].filter(Boolean).join('. ')
  const pending = {
    workspaceId: props.workspace.id,
    send,
    draft: request(text),
    suggestions: suggestions.value.map(request),
  }
  emit('handoff')
  // All workspaces has no chat panel until the selected workspace opens.
  if (route.meta.sidebarType === SIDEBAR_TYPES.ALL_WORKSPACES) {
    await router.push({
      name: 'workspace',
      params: { workspaceId: pending.workspaceId },
    })
  }
  store.dispatch('assistant/setPendingPrompt', pending)
  $bus.$emit('toggle-right-sidebar', true)
}
</script>
