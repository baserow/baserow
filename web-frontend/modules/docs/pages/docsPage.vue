<template>
  <DocsPageEditor
    v-if="page"
    :key="page.id"
    :page="page"
    :workspace-id="docs.workspace.id"
    :read-only="!canEdit"
    :can-comment="canComment"
    @rename="rename"
  />
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useStore } from 'vuex'
import { useRoute, useRouter } from 'vue-router'
import { useNuxtApp, createError, useHead } from '#imports'

import { notifyIf } from '@baserow/modules/core/utils/error'
import DocsPageEditor from '@baserow/modules/docs/components/DocsPageEditor'
import DocsService from '@baserow/modules/docs/services/docs'

definePageMeta({
  layout: 'app',
  useRouteApplicationParam: 'docsId',
  middleware: [
    'settings',
    'authenticated',
    'workspacesAndApplications',
    'selectDocs',
  ],
})

const store = useStore()
const route = useRoute()
const router = useRouter()
const { $client, $hasPermission, $i18n: i18n, $realtime } = useNuxtApp()

// Read once: the next route's middleware selects another application before
// this page unmounts, which would unsubscribe from the wrong docs.
const docs = ref(store.getters['application/getSelected'])

const page = computed(() =>
  docs.value?.pages.find((p) => p.id === parseInt(route.params.pageId))
)
if (!page.value) {
  throw createError({ statusCode: 404, message: 'Page not found.' })
}

// The page can disappear while open, when someone deletes it or an undo removes
// it. The reader then moves to the first page instead of a blank screen.
// Leaving for another route also clears the page, so that is ignored.
watch(page, (current) => {
  const [first] = [...(docs.value?.pages || [])].sort(
    (a, b) => a.order - b.order || a.id - b.id
  )
  const stillHere =
    route.name === 'docs-page' &&
    parseInt(route.params.docsId) === docs.value?.id
  if (!current && first && stillHere) {
    store.dispatch('toast/info', {
      title: i18n.t('docsPageEditor.deleted'),
    })
    router.replace({
      name: 'docs-page',
      params: { docsId: docs.value.id, pageId: first.id },
    })
  }
})

const canEdit = computed(() =>
  $hasPermission('docs.update_page', docs.value, docs.value.workspace.id)
)

const canComment = computed(() =>
  $hasPermission('docs.create_comment', docs.value, docs.value.workspace.id)
)

useHead(() => ({ title: page.value?.title || docs.value?.name || '' }))

async function rename(title) {
  const oldPages = docs.value.pages
  const pages = oldPages.map((p) =>
    p.id === page.value.id ? { ...p, title } : p
  )
  await store.dispatch('application/forceUpdate', {
    application: docs.value,
    data: { pages },
  })
  try {
    await DocsService($client).updatePage(page.value.id, title)
  } catch (error) {
    await store.dispatch('application/forceUpdate', {
      application: docs.value,
      data: { pages: oldPages },
    })
    notifyIf(error, 'docs')
  }
}

onMounted(() => {
  $realtime.subscribe('docs', { docs_id: docs.value.id })
})

onBeforeUnmount(() => {
  $realtime.unsubscribe('docs', { docs_id: docs.value.id })
})
</script>
