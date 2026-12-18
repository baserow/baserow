<template>
  <SidebarApplication :workspace="workspace" :application="application">
    <template #body>
      <ul class="tree__subs">
        <li
          v-for="page in orderedPages"
          :key="page.id"
          v-sortable="{
            id: page.id,
            update: orderPages,
            marginTop: -1.5,
            enabled: can('docs.order_pages'),
          }"
          class="tree__sub"
          :class="{ active: page.id === selectedPageId }"
        >
          <nuxt-link
            class="tree__sub-link"
            :to="{
              name: 'docs-page',
              params: { docsId: application.id, pageId: page.id },
            }"
            :title="page.title"
          >
            {{ page.title || $t('docsPageEditor.untitled') }}
          </nuxt-link>
          <a
            v-if="can('docs.delete_page') && orderedPages.length > 1"
            class="tree__options"
            :title="$t('action.delete')"
            @click="confirmDelete(page)"
          >
            <i class="iconoir-bin"></i>
          </a>
        </li>
      </ul>
      <a
        v-if="can('docs.create_page')"
        class="tree__sub-add"
        @click="createPage()"
      >
        <i class="tree__sub-add-icon iconoir-plus"></i>
        {{ $t('sidebarComponentDocs.createPage') }}
      </a>
      <ConfirmModal
        ref="deleteModal"
        :title="$t('sidebarComponentDocs.deleteTitle')"
        :message="
          $t('sidebarComponentDocs.deleteMessage', {
            name: pageToDelete?.title || $t('docsPageEditor.untitled'),
          })
        "
        :confirm-label="$t('action.delete')"
        :loading="deleting"
        danger
        @confirm="deletePage"
      />
    </template>
  </SidebarApplication>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useStore } from 'vuex'
import { useNuxtApp } from '#imports'

import SidebarApplication from '@baserow/modules/core/components/sidebar/SidebarApplication'
import ConfirmModal from '@baserow/modules/core/components/modals/ConfirmModal'
import { notifyIf } from '@baserow/modules/core/utils/error'
import DocsService from '@baserow/modules/docs/services/docs'

const props = defineProps({
  application: { type: Object, required: true },
  workspace: { type: Object, required: true },
})

const { $client, $hasPermission } = useNuxtApp()
const store = useStore()
const route = useRoute()
const router = useRouter()
const service = DocsService($client)

const orderedPages = computed(() =>
  [...props.application.pages].sort((a, b) => a.order - b.order || a.id - b.id)
)
const selectedPageId = computed(() =>
  route.name === 'docs-page' ? parseInt(route.params.pageId) : null
)

const can = (operation) =>
  $hasPermission(operation, props.application, props.workspace.id)

const setPages = (pages) =>
  store.dispatch('application/forceUpdate', {
    application: props.application,
    data: { pages },
  })

async function createPage() {
  try {
    const { data } = await service.createPage(props.application.id)
    await setPages([...props.application.pages, data])
    await router.push({
      name: 'docs-page',
      params: { docsId: props.application.id, pageId: data.id },
    })
  } catch (error) {
    notifyIf(error, 'docs')
  }
}

// Deleting a page also deletes what others wrote on it, so it's confirmed.
const deleteModal = ref(null)
const pageToDelete = ref(null)
const deleting = ref(false)

function confirmDelete(page) {
  pageToDelete.value = page
  deleteModal.value.show()
}

async function deletePage() {
  const page = pageToDelete.value
  deleting.value = true
  try {
    await service.deletePage(page.id)
    await setPages(props.application.pages.filter((p) => p.id !== page.id))
    if (selectedPageId.value === page.id) {
      await router.push({
        name: 'docs-page',
        params: {
          docsId: props.application.id,
          pageId: orderedPages.value[0].id,
        },
      })
    }
    deleteModal.value.hide()
  } catch (error) {
    notifyIf(error, 'docs')
  } finally {
    deleting.value = false
  }
}

async function orderPages(order) {
  const oldPages = props.application.pages
  await setPages(
    oldPages.map((page) => ({ ...page, order: order.indexOf(page.id) + 1 }))
  )
  try {
    await service.orderPages(props.application.id, order)
  } catch (error) {
    await setPages(oldPages)
    notifyIf(error, 'docs')
  }
}
</script>
