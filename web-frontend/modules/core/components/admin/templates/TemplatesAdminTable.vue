<template>
  <CrudTable
    ref="crudTable"
    :columns="columns"
    :service="service"
    row-id-key="id"
    :filters="filters"
    :search-placeholder="$t('templatesAdmin.searchPlaceholder')"
    @open-review="showReviewModal"
    @row-context="onRowContext"
  >
    <template #title>
      {{ $t('templatesAdmin.title') }}
    </template>
    <template #subtitle>
      {{ $t('templatesAdmin.subtitle') }}
    </template>
    <template #no-results>
      <p>{{ $t(TABS[tabIndex].empty) }}</p>
    </template>
    <template #header-filters>
      <div class="templates-admin-tabs">
        <Tabs
          v-model:selected-index="tabIndex"
          header-no-padding
          content-no-padding
        >
          <Tab v-for="tab in tabs" :key="tab.state" :title="tab.title"></Tab>
        </Tabs>
      </div>
    </template>
    <template #menus="slotProps">
      <!-- Before the reject modal, which opens on top of it. -->
      <TemplateReviewModal
        ref="reviewModal"
        :template="reviewRow"
        :preview-only="previewing"
        :can-close="!rejecting"
        @reject="showRejectModal"
        @reviewed="reviewed"
      ></TemplateReviewModal>
      <RejectTemplateModal
        ref="rejectModal"
        :template="rejectRow"
        :request="reject"
        @done="reviewed"
        @hidden="rejectHidden"
      ></RejectTemplateModal>
      <RejectTemplateModal
        ref="blockModal"
        :template="blockRow"
        block
        :request="block"
      ></RejectTemplateModal>
      <TemplateAdminContext
        ref="adminContext"
        :template="contextRow"
        @view="showInTemplates"
        @preview="showPreviewModal"
        @unlist="showRejectModal"
        @block="showBlockModal"
        @delete="showDeleteModal"
        @changed="reviewed"
      ></TemplateAdminContext>
      <DeleteUserTemplateModal
        ref="deleteModal"
        :template="deletedRow"
        @deleted="(id) => deleted(id, slotProps.deleteRow)"
      ></DeleteUserTemplateModal>
      <TemplateModal ref="templateModal" source="admin"></TemplateModal>
    </template>
  </CrudTable>
</template>

<script setup>
import { computed, nextTick, onMounted, provide, ref, watch } from 'vue'
import { useNuxtApp, useRoute, useRouter } from '#app'

import CrudTable from '@baserow/modules/core/components/crudTable/CrudTable'
import CrudTableColumn from '@baserow/modules/core/crudTable/crudTableColumn'
import TemplatesAdminService from '@baserow/modules/core/services/admin/templates'
import TemplateNameField from '@baserow/modules/core/components/admin/templates/fields/TemplateNameField'
import TemplateAuthorField from '@baserow/modules/core/components/admin/templates/fields/TemplateAuthorField'
import TemplateReasonField from '@baserow/modules/core/components/admin/templates/fields/TemplateReasonField'
import TemplateSubmittedField from '@baserow/modules/core/components/admin/templates/fields/TemplateSubmittedField'
import TemplateUsedField from '@baserow/modules/core/components/admin/templates/fields/TemplateUsedField'
import TemplatePrivateLinkField from '@baserow/modules/core/components/admin/templates/fields/TemplatePrivateLinkField'
import TemplateReviewActionsField from '@baserow/modules/core/components/admin/templates/fields/TemplateReviewActionsField'
import RejectTemplateModal from '@baserow/modules/core/components/admin/templates/RejectTemplateModal'
import TemplateReviewModal from '@baserow/modules/core/components/admin/templates/TemplateReviewModal'
import TemplateAdminContext from '@baserow/modules/core/components/admin/templates/contexts/TemplateAdminContext'
import DeleteUserTemplateModal from '@baserow/modules/core/components/template/DeleteUserTemplateModal'
import TemplateModal from '@baserow/modules/core/components/template/TemplateModal'
import { useTemplateReview } from '@baserow/modules/core/composables/useTemplateReview'
import {
  TEMPLATE_MODERATION,
  useTemplateModeration,
} from '@baserow/modules/core/composables/useTemplateModeration'
import { notifyIf } from '@baserow/modules/core/utils/error'

const TABS = [
  {
    state: 'in_review',
    name: 'templatesAdmin.inReview',
    empty: 'templatesAdmin.inReviewEmpty',
  },
  {
    state: 'public',
    name: 'templatesAdmin.public',
    empty: 'templatesAdmin.publicEmpty',
  },
  {
    state: 'rejected',
    name: 'templatesAdmin.rejectedTab',
    empty: 'templatesAdmin.rejectedEmpty',
  },
  {
    state: 'blocked',
    name: 'templatesAdmin.blockedTab',
    empty: 'templatesAdmin.blockedEmpty',
  },
  {
    state: 'private',
    name: 'templatesAdmin.privateTab',
    empty: 'templatesAdmin.privateEmpty',
  },
]

const { $client, $i18n, $store } = useNuxtApp()
const route = useRoute()
const router = useRouter()

const service = TemplatesAdminService($client)
const { decide } = useTemplateReview()
const crudTable = ref(null)
const tabIndex = ref(tabIndexOf(route.query.tab))
const counts = computed(() => $store.getters['templatesAdmin/counts'])
const reviewRow = ref({})
const previewing = ref(false)
const reviewModal = ref(null)
const rejectRow = ref({})
const rejecting = ref(false)
const rejectModal = ref(null)
const blockRow = ref({})
const blockModal = ref(null)
const contextRow = ref(null)
const adminContext = ref(null)
const deletedRow = ref({})
const deleteModal = ref(null)
const templateModal = ref(null)

const moderation = useTemplateModeration(({ id }) => refreshRows(id), {
  showsCounts: true,
})
provide(TEMPLATE_MODERATION, moderation)

const state = computed(() => TABS[tabIndex.value].state)
const filters = computed(() => ({ state: state.value }))

const tabs = computed(() =>
  TABS.map(({ state, name }) => ({
    state,
    title: counts.value
      ? $i18n.t('templatesAdmin.tabCount', {
          name: $i18n.t(name),
          count: counts.value[state],
        })
      : $i18n.t(name),
  }))
)

async function fetchCounts() {
  try {
    await $store.dispatch('templatesAdmin/fetchCounts')
  } catch (error) {
    notifyIf(error, 'template')
  }
}

function tabIndexOf(tab) {
  return Math.max(
    TABS.findIndex(({ state }) => state === tab),
    0
  )
}

function dropTemplateFromUrl() {
  if (route.query.template) {
    router.replace({ query: { ...route.query, template: undefined } })
  }
}

onMounted(() => {
  fetchCounts()
  dropTemplateFromUrl()
})
watch(
  () => [route.query.tab, route.query.template],
  ([tab, template]) => {
    const index = tabIndexOf(tab)
    if (template) {
      crudTable.value?.setSearch('')
    }
    if (index !== tabIndex.value) {
      tabIndex.value = index
    } else if (template) {
      fetchCounts()
    }
    dropTemplateFromUrl()
  }
)
watch(tabIndex, () => {
  fetchCounts()
  if (route.query.tab !== state.value) {
    router.replace({ query: { ...route.query, tab: state.value } })
  }
})

function showReviewModal(row) {
  if (rejecting.value) {
    return
  }
  adminContext.value?.hide()
  reviewRow.value = row
  previewing.value = false
  reviewModal.value.show()
}

function showPreviewModal(row) {
  reviewRow.value = row
  previewing.value = true
  reviewModal.value.show()
}

function reject(template, reason) {
  return decide(template, template.reject_unlists ? 'unlist' : 'reject', reason)
}

function block(template, reason) {
  return moderation.moderate(template, 'block', reason)
}

function showRejectModal(row) {
  if (rejecting.value) {
    return
  }
  rejectRow.value = row
  rejecting.value = true
  rejectModal.value.show()
}

function showBlockModal(row) {
  if (moderation.isModerating(row.id)) {
    return
  }
  blockRow.value = row
  blockModal.value.show()
}

async function rejectHidden() {
  rejecting.value = false
  await nextTick()
  reviewModal.value.focusReject()
}

/**
 * Opens the menu of the row next to its button, or at the pointer for a right
 * click, or closes it when it's already open for the row.
 */
function onRowContext({ row, event, target }) {
  event.preventDefault()
  if (target === undefined) {
    target = { left: event.clientX, top: event.clientY }
  }
  const action = row.id === contextRow.value?.id ? 'toggle' : 'show'
  contextRow.value = row
  adminContext.value[action](target, 'bottom', 'right', 4)
}

function showInTemplates(row) {
  templateModal.value.showShared(row.name)
}

function showDeleteModal(row) {
  deletedRow.value = row
  deleteModal.value.show()
}

/**
 * Drops the deleted template from the list right away, then refreshes the list
 * and the counts, also when it was already deleted, for example by its author.
 */
function deleted(id, deleteRow) {
  deleteRow(id)
  reviewed(id)
}

function reviewed(id) {
  return moderation.refresh({ id })
}

async function refreshRows(id) {
  if (reviewRow.value.id === id) {
    reviewModal.value?.hide()
  }
  await crudTable.value?.refresh()
  await focusRow(id)
}

async function focusRow(id) {
  await nextTick()
  if (document.activeElement && document.activeElement !== document.body) {
    return
  }
  const button = crudTable.value?.$el.querySelector(
    `[data-template-id="${id}"] button`
  )
  if (button) {
    button.focus()
  } else {
    crudTable.value?.focus()
  }
}

const STATE_COLUMNS = {
  in_review: () => [
    new CrudTableColumn(
      'submitted',
      () => $i18n.t('templatesAdmin.submitted'),
      TemplateSubmittedField,
      true
    ),
  ],
  public: () => [usedColumn()],
  rejected: () => [reasonColumn()],
  blocked: () => [reasonColumn()],
  private: () => [
    new CrudTableColumn(
      'private_link',
      () => $i18n.t('templatesAdmin.privateLink'),
      TemplatePrivateLinkField,
      true
    ),
    usedColumn(),
  ],
}

function usedColumn() {
  return new CrudTableColumn(
    'used',
    () => $i18n.t('templatesAdmin.used'),
    TemplateUsedField,
    true
  )
}

function reasonColumn() {
  return new CrudTableColumn(
    'reason',
    () => $i18n.t('templatesAdmin.reason'),
    TemplateReasonField
  )
}

const columns = computed(() => [
  new CrudTableColumn(
    'name',
    () => $i18n.t('templatesAdmin.template'),
    TemplateNameField,
    true,
    true
  ),
  new CrudTableColumn(
    'author',
    () => $i18n.t('templatesAdmin.author'),
    TemplateAuthorField,
    true
  ),
  ...STATE_COLUMNS[state.value](),
  new CrudTableColumn(
    'actions',
    '',
    TemplateReviewActionsField,
    false,
    false,
    true
  ),
])
</script>
