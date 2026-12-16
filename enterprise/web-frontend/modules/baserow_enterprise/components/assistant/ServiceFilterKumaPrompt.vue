<template>
  <KumaInlinePrompt
    ref="kumaPrompt"
    :key="`${target?.kind}:${target?.id}:${actionParameters.table_id}`"
    :label="target?.name || ''"
    :icon-only="!builder"
    :submit-label="$t('kumaInlinePrompt.createFilters')"
    :working-label="$t('serviceFilterKumaPrompt.working')"
    :chat-open="
      matchesTarget(store.getters['assistant/currentChat']?.serviceFilter)
    "
    :chat-working="
      store.getters['assistant/runningServiceFilters'].some(matchesTarget)
    "
    can-chat
    :use-saved-chat="!builder"
    error-name="dataSource"
    :suggestions="suggestions"
    :needs-clarification="clarification.length > 0"
    :enabled="Boolean(target?.id)"
    :title="$t('serviceFilterKumaPrompt.title')"
    :placeholder="$t('serviceFilterKumaPrompt.placeholder')"
    :blocked-message="blockedMessage"
    :action="builder ? 'draft_service_filters' : 'update_service_filters'"
    :parameters="actionParameters"
    @chat="openChat"
    @active="setBusy"
    @completed="apply"
    @dismissed="clearFeedback"
  />
</template>

<script setup>
import { computed, inject, onBeforeUnmount, ref, toValue, watch } from 'vue'
import { useStore } from 'vuex'
import isEqual from 'lodash/isEqual'
import { filterSuggestions } from '@baserow/modules/database/utils/fieldSuggestions'
import KumaInlinePrompt from '@baserow_enterprise/components/assistant/KumaInlinePrompt'

const app = useNuxtApp()
const store = useStore()
const t = (key) => app.$i18n.t(key)

const injectedTarget = inject('serviceFilterTarget', null)
const target = computed(() => toValue(injectedTarget))
const serviceFilters = inject('serviceFilters', null)
const filterForm = inject('serviceFilterForm', null)

const kumaPrompt = ref(null)
const builder = computed(() => target.value?.kind === 'builder_data_source')
const draft = computed(() => filterForm?.getDraft?.())
const inheritedFilters = inject('inheritedServiceFilters', null)
const clarification = ref([])
const suggestions = computed(() =>
  draft.value && target.value
    ? filterSuggestions(
        filterForm.getFields(),
        [...draft.value.filters, ...(toValue(inheritedFilters) || [])],
        app.$registry.getAll('viewFilter'),
        app.$i18n.t,
        {
          pageParameters: target.value.pageParameters,
          hasUserSource: target.value.hasUserSource,
          clarification: clarification.value,
        }
      )
    : []
)
function matchesTarget(serviceFilter) {
  const { kind, id, table_id: tableId } = actionParameters.value
  return (
    serviceFilter?.kind === kind &&
    serviceFilter?.id === id &&
    serviceFilter?.table_id === tableId
  )
}

function openChat(draft) {
  const { kind, id, name } = target.value
  store.dispatch('assistant/setPendingPrompt', {
    workspaceId: store.getters['workspace/getSelected'].id,
    suggestions: suggestions.value,
    serviceFilter: {
      kind,
      id,
      name: name || '',
      table_id: actionParameters.value.table_id,
    },
    draft,
  })
  app.$bus.$emit('toggle-right-sidebar', true)
}

let priorFilters
function setBusy(busy) {
  if (busy) {
    priorFilters = draft.value?.filters
    filterForm?.highlightChangesSince?.(null)
  }
  filterForm?.setFrozen(busy)
}
function apply(result, undo) {
  clarification.value = result?.clarification_field_ids || []
  if (result?.draft) {
    const current = new Map(
      draft.value.filters.map((filter) => [String(filter.id), filter])
    )
    const filters = result.draft.filters.map((filter) => {
      const row = current.get(String(filter.id))
      return { ...row, ...filter, id: row?.id ?? filter.id }
    })
    const next = { ...result.draft, filters }
    if (!isEqual(next, draft.value)) filterForm.applyDraft(next)
  }
  filterForm?.highlightChangesSince?.(undo ? null : (priorFilters ?? null))
}

const hasUnsavedChanges = computed(
  () => serviceFilters?.hasUnsavedChanges() ?? false
)

const blockedMessage = computed(() => {
  if (serviceFilters?.hasUnsavedTableChange?.()) {
    return t('serviceFilterKumaPrompt.unsavedTable')
  }
  if (!builder.value && hasUnsavedChanges.value) {
    return t('serviceFilterKumaPrompt.unsavedChanges')
  }
  return ''
})

// A manual edit becomes the latest action in the shared undo history.
watch(hasUnsavedChanges, (unsaved) => {
  if (unsaved) {
    kumaPrompt.value?.dismiss()
  }
})
function clearFeedback() {
  clarification.value = []
  filterForm?.highlightChangesSince?.(null)
}
onBeforeUnmount(() => {
  filterForm?.setFrozen(false)
  filterForm?.highlightChangesSince?.(null)
})

const actionParameters = computed(() => ({
  ...(builder.value && draft.value ? { draft: draft.value } : {}),
  kind: target.value?.kind,
  id: target.value?.id,
  table_id: serviceFilters?.getSelectedTableId?.() ?? null,
}))
</script>
