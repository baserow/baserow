<template>
  <div class="data-source-context__items">
    <DataSourceItem
      v-for="dataSource in dataSources"
      :key="dataSource.id"
      v-sortable="{
        id: dataSource.id,
        update: move,
        handle: '[data-sortable-handle]',
      }"
      :data-source="dataSource"
      :shared="page.shared"
      :reorder-only="highlightedId !== null"
      :highlighted="dataSource.id === highlightedId"
      @delete="$emit('delete', $event)"
      @edit="$emit('edit', $event)"
      @share="$emit('share', $event)"
    />
  </div>
</template>

<script setup>
import DataSourceItem from '@baserow/modules/builder/components/dataSource/DataSourceItem'
import { notifyIf } from '@baserow/modules/core/utils/error'

const props = defineProps({
  page: { type: Object, required: true },
  highlightedId: { type: Number, default: null },
})
defineEmits(['delete', 'edit', 'share'])

const { $store } = useNuxtApp()
const dataSources = computed(() =>
  $store.getters['dataSource/getPageDataSources'](props.page)
)

async function move(newOrder, oldOrder, movedId, beforeId) {
  try {
    await $store.dispatch('dataSource/move', {
      page: props.page,
      dataSourceId: movedId,
      beforeDataSourceId: beforeId,
    })
  } catch (error) {
    notifyIf(error)
  }
}
</script>
