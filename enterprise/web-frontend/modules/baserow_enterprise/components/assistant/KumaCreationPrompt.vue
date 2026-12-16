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
import { viewSuggestions } from '@baserow/modules/database/utils/fieldSuggestions'
import KumaInlinePrompt from '@baserow_enterprise/components/assistant/KumaInlinePrompt'

const props = defineProps({
  kind: { type: String, required: true },
  workspace: { type: Object, required: true },
  database: { type: Object, default: null },
  table: { type: Object, default: null },
  fields: { type: Array, default: () => [] },
})
const emit = defineEmits(['dismissed', 'handoff'])
const { $bus, $client, $registry } = useNuxtApp()
const store = useStore()
const router = useRouter()
const route = useRoute()
const { t, tm, rt } = useI18n()
const templates = ref([])
onMounted(async () => {
  if (props.kind !== 'database') return
  try {
    const { data } = await TemplateService($client).fetchAll()
    const names = data
      .flatMap(({ templates }) => templates)
      .filter((template) => template.open_application === null && template.name)
      .map((template) => template.name)
    templates.value = sampleSize(uniq(names), 3)
  } catch (error) {
    error.handler?.handled()
  }
})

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
  if (props.kind === 'database') {
    return [
      ...templates.value.map((name) =>
        t('fieldSuggestions.templateDatabase', { name })
      ),
      ...sampleSize(['projectTracker', 'eventPlanning', 'bookCatalog'], 3).map(
        (key) => t('fieldSuggestions.' + key)
      ),
    ].slice(0, 3)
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
  return sampleSize(tm('kumaCreation.' + props.kind + 'Examples'), 3).map(
    (example) => rt(example)
  )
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
