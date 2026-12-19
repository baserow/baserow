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
            class="tree__options"
            :title="$t('sidebarComponentDocs.pageOptions')"
            @click="openPageMenu(page, $event.currentTarget)"
            @mousedown.stop
          >
            <i class="baserow-icon-more-vertical"></i>
          </a>
        </li>
      </ul>
      <Context ref="pageContext" overflow-scroll max-height-if-outside-viewport>
        <ul v-if="menuPage" class="context__menu">
          <li class="context__menu-item">
            <a
              class="context__menu-item-link"
              @click="exportMarkdown(menuPage)"
            >
              <i class="context__menu-item-icon iconoir-download"></i>
              {{ $t('sidebarComponentDocs.exportMarkdown') }}
            </a>
          </li>
          <li
            v-if="can('docs.delete_page') && orderedPages.length > 1"
            class="context__menu-item context__menu-item--with-separator"
          >
            <a
              class="context__menu-item-link context__menu-item-link--delete"
              @click="deletePage(menuPage)"
            >
              <i class="context__menu-item-icon iconoir-bin"></i>
              {{ $t('action.delete') }}
            </a>
          </li>
        </ul>
      </Context>
      <a
        v-if="can('docs.create_page')"
        class="tree__sub-add"
        @click="createPage()"
      >
        <i class="tree__sub-add-icon iconoir-plus"></i>
        {{ $t('sidebarComponentDocs.createPage') }}
      </a>
    </template>
  </SidebarApplication>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useStore } from 'vuex'
import { useNuxtApp } from '#imports'

import SidebarApplication from '@baserow/modules/core/components/sidebar/SidebarApplication'
import Context from '@baserow/modules/core/components/Context'
import { notifyIf } from '@baserow/modules/core/utils/error'
import DocsService from '@baserow/modules/docs/services/docs'
import { getDocsPages } from '@baserow/modules/docs/editor/pageLink'
import {
  markdownFileName,
  pageContentToJSON,
  pageDocToJSON,
  pageJSONToMarkdown,
} from '@baserow/modules/docs/utils/markdown'
import { getOpenPageSync } from '@baserow/modules/docs/utils/pageSync'

const props = defineProps({
  application: { type: Object, required: true },
  workspace: { type: Object, required: true },
})

const { $client, $hasPermission, $i18n } = useNuxtApp()
const store = useStore()
const route = useRoute()
const router = useRouter()
const service = DocsService($client)
const pageContext = ref(null)
// The page whose ⋯ menu is open.
const menuPage = ref(null)

function openPageMenu(page, trigger) {
  menuPage.value = page
  pageContext.value.toggle(trigger, 'bottom', 'right', 0)
}

// Returns the page as it is in the editor when it's open here, with edits that
// may not be saved yet, else as it's saved. Image URLs are always fetched,
// because the ones the editor got when it opened can have expired.
async function getPageJSON(pageId) {
  const { data } = await service.getContent(pageId)
  const open = getOpenPageSync(pageId)
  const json = open?.loaded
    ? pageDocToJSON(open.doc)
    : pageContentToJSON(data.content)
  return { json, imageUrls: data.image_urls }
}

// Downloads the page as `<title>.md`. Links to other pages point at them in
// Baserow.
async function exportMarkdown(page) {
  pageContext.value.hide()
  try {
    const { json, imageUrls } = await getPageJSON(page.id)
    const markdown = pageJSONToMarkdown(json, {
      i18n: $i18n,
      imageUrls,
      getPages: () => getDocsPages(store, props.application.id),
      getPageUrl: (linked) =>
        new URL(
          router.resolve({
            name: 'docs-page',
            params: { docsId: linked.docs_id, pageId: linked.id },
          }).href,
          window.location.origin
        ).href,
    })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(
      new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
    )
    link.download = markdownFileName(page.title)
    link.click()
    // Later, so the browser has started the download.
    setTimeout(() => URL.revokeObjectURL(link.href))
  } catch (error) {
    notifyIf(error, 'docs')
  }
}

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
      // The new page focuses its title, to name it right away.
      state: { focusDocsTitle: true },
    })
  } catch (error) {
    notifyIf(error, 'docs')
  }
}

// The page goes to the trash, so it can be restored from the toast, the trash
// or with undo.
async function deletePage(page) {
  pageContext.value.hide()
  try {
    await service.deletePage(page.id)
    // Moves away first: a page that disappears while open says that someone
    // else deleted it.
    if (selectedPageId.value === page.id) {
      await router.push({
        name: 'docs-page',
        params: {
          docsId: props.application.id,
          pageId: orderedPages.value.find((p) => p.id !== page.id).id,
        },
      })
    }
    await setPages(props.application.pages.filter((p) => p.id !== page.id))
    await store.dispatch('toast/restore', {
      trash_item_type: 'docs_page',
      trash_item_id: page.id,
    })
  } catch (error) {
    notifyIf(error, 'docs')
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
