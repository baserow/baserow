<template>
  <ul ref="list" class="node-explorer-restrictions__list">
    <li
      v-for="item in visibleItems"
      :key="item.key"
      class="node-explorer-restrictions__item"
      tabindex="-1"
    >
      <i class="iconoir-lock" aria-hidden="true" />
      <slot :item="item">{{ item.name }}</slot>
    </li>
  </ul>
  <Paginator
    v-if="totalPages > 1"
    :page="page"
    :total-pages="totalPages"
    @change-page="changePage"
  />
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import Paginator from '@baserow/modules/core/components/Paginator'

// Explanations can wrap. Keep a bounded page of rows without assuming a
// fixed height like the selectable tree does.
const PAGE_SIZE = 40
const props = defineProps({ items: { type: Array, required: true } })
const list = ref(null)
const page = ref(1)
const totalPages = computed(() => Math.ceil(props.items.length / PAGE_SIZE))
const visibleItems = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return props.items.slice(start, start + PAGE_SIZE)
})
watch(totalPages, (total) => {
  page.value = Math.max(1, Math.min(page.value, total))
})

async function changePage(next) {
  page.value = next
  await nextTick()
  list.value?.firstElementChild?.focus()
}
</script>
