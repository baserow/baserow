<template>
  <div class="filters__content docs-database-view-filters">
    <div class="docs-database-view-filters__hint">
      {{ $t('docsDatabaseView.filtersHint') }}
    </div>
    <div v-if="!filters.length" class="filters__none">
      <div class="filters__none-title">
        {{ $t('docsDatabaseView.noFiltersTitle') }}
      </div>
      <div class="filters__none-description">
        {{ $t('docsDatabaseView.noFiltersText') }}
      </div>
    </div>
    <ViewFieldConditionsForm
      v-else
      :filters="formFilters"
      :disable-filter="readOnly"
      :filter-read-only="readOnly"
      :filter-type="filterType"
      :fields="fields"
      :view="view"
      :read-only="readOnly"
      :can-add-filter-groups="false"
      sorted
      scrollable
      class="filters__items--with-padding"
      @delete-filter="deleteFilter"
      @update-filter="updateFilter"
      @update-filter-type="
        $emit('update', { filterType: $event.value === 'OR' ? 'OR' : 'AND' })
      "
    />
    <div v-if="!readOnly" class="context__footer">
      <ButtonText icon="iconoir-plus" @click.prevent="addFilter">
        {{ $t('docsDatabaseView.addFilter') }}
      </ButtonText>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useNuxtApp } from '#imports'
import { ulid } from 'ulid'
import ViewFieldConditionsForm from '@baserow/modules/database/components/view/ViewFieldConditionsForm'
import { getFirstCompatibleFilterType } from '@baserow/modules/database/utils/field'

/**
 * Edits the filters of a database view block. They are stored in the block,
 * not in the view, so the form only reports the new list.
 */
const props = defineProps({
  filters: { type: Array, required: true },
  filterType: { type: String, required: true },
  // Every field of the table the reader can see.
  fields: { type: Array, required: true },
  // Some value inputs, like the one of link to table fields, need the view.
  view: { type: Object, default: undefined },
  readOnly: { type: Boolean, default: false },
})
const emit = defineEmits(['update'])

const { $registry } = useNuxtApp()

// The value inputs expect `preload_values`, which the block doesn't store.
const formFilters = computed(() =>
  props.filters.map((filter) => ({ preload_values: {}, ...filter }))
)

function addFilter() {
  const filterTypes = $registry.getAll('viewFilter')
  const field = props.fields
    .slice()
    .sort((a, b) => b.primary - a.primary)
    .find((f) => getFirstCompatibleFilterType(f, filterTypes))
  if (!field) return
  const filterType = getFirstCompatibleFilterType(field, filterTypes)
  emit('update', {
    filters: [
      ...props.filters,
      {
        id: ulid(),
        field: field.id,
        type: filterType.type,
        value: filterType.getDefaultValue(field),
      },
    ],
  })
}

function updateFilter({ filter, values }) {
  const changes = {}
  for (const key of ['field', 'type', 'value']) {
    if (key in values) changes[key] = values[key]
  }
  emit('update', {
    filters: props.filters.map((f) =>
      f.id === filter.id ? { ...f, ...changes } : f
    ),
  })
}

function deleteFilter(filter) {
  emit('update', { filters: props.filters.filter((f) => f.id !== filter.id) })
}
</script>
