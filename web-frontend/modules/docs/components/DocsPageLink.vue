<template>
  <NodeViewWrapper
    as="span"
    class="docs-page-link"
    :class="{
      'docs-page-link--deleted': !page,
      'docs-page-link--selected': selected,
    }"
    contenteditable="false"
  >
    <a
      v-if="page"
      class="docs-page-link__link"
      :href="href"
      draggable="false"
      @click.prevent="open"
    >
      <i class="docs-page-link__icon iconoir-page" aria-hidden="true"></i>
      <span class="docs-page-link__title">{{ title }}</span>
    </a>
    <span v-else class="docs-page-link__link">
      <i class="docs-page-link__icon iconoir-page" aria-hidden="true"></i>
      <span class="docs-page-link__title">{{ title }}</span>
    </span>
  </NodeViewWrapper>
</template>

<script setup>
import { computed } from 'vue'
import { NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'
import { useNuxtApp } from '#imports'

import {
  findLinkedPage,
  pageTitle,
} from '@baserow/modules/docs/editor/pageLink'

const props = defineProps(nodeViewProps)

const { $router, $i18n } = useNuxtApp()

// The store's pages are reactive, so the title follows renames and the chip
// says "Deleted page" as soon as the page is trashed.
const page = computed(() =>
  findLinkedPage(props.extension.options.getPages(), props.node.attrs.pageId)
)
const title = computed(() => pageTitle($i18n, page.value))
const route = computed(() => ({
  name: 'docs-page',
  params: { docsId: page.value.docs_id, pageId: page.value.id },
}))
const href = computed(() => $router.resolve(route.value).href)

function open(event) {
  if (event.metaKey || event.ctrlKey) {
    window.open(href.value, '_blank')
  } else {
    $router.push(route.value)
  }
}
</script>
