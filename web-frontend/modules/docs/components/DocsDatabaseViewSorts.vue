<template>
  <div class="sortings__content docs-database-view-sorts">
    <div class="docs-database-view-sorts__hint">
      {{ $t('docsDatabaseView.sortsHint') }}
    </div>
    <div v-if="!sorts.length" class="sortings__none">
      <div class="sortings__none-title">
        {{ $t('docsDatabaseView.noSortsTitle') }}
      </div>
      <div class="sortings__none-description">
        {{ $t('docsDatabaseView.noSortsText') }}
      </div>
    </div>
    <div v-else class="sortings__items">
      <div
        v-for="(sort, index) in sorts"
        :key="sort.field"
        v-sortable="{
          id: sort.field,
          update: orderSorts,
          handle: '[data-sort-handle]',
          enabled: !readOnly,
          marginTop: -8,
          marginTopLast: 8,
          marginLeft: 16,
          marginRight: 16,
        }"
        class="sortings__item docs-database-view-sorts__item"
      >
        <a v-if="!readOnly" class="sortings__handle" data-sort-handle></a>
        <a v-if="!readOnly" class="sortings__remove" @click="deleteSort(index)">
          <i class="iconoir-xmark"></i>
        </a>
        <div class="sortings__description">
          {{
            index === 0
              ? $t('viewSortContext.sortBy')
              : $t('viewSortContext.thenBy')
          }}
        </div>
        <div class="sortings__field">
          <Dropdown
            :value="sort.field"
            :disabled="readOnly"
            :fixed-items="true"
            class="dropdown--floating"
            @input="updateSort(index, { field: $event })"
          >
            <DropdownItem
              v-for="field in sortableFields"
              :key="field.id"
              :name="field.name"
              :value="field.id"
              :disabled="sort.field !== field.id && usedFields.has(field.id)"
            ></DropdownItem>
          </Dropdown>
        </div>
        <ViewSortOrder
          v-if="getField(sort.field)"
          :disabled="readOnly"
          :sort-types="getSortTypes(getField(sort.field))"
          :type="sortType(sort)"
          :order="sort.order"
          @update-order="updateSort(index, $event)"
        />
        <i
          v-else
          v-tooltip="$t('viewFilterContext.relatedFieldNotFound')"
          class="iconoir-warning-triangle color-error"
        ></i>
      </div>
    </div>
    <div v-if="!readOnly && availableFields.length" class="context__footer">
      <ButtonText
        ref="addToggle"
        icon="iconoir-plus"
        @click="addDropdown.toggle(addToggle.$el)"
      >
        {{ $t('docsDatabaseView.addSort') }}
      </ButtonText>
      <div class="sortings__add">
        <Dropdown
          ref="addDropdown"
          :show-input="false"
          :fixed-items="true"
          @input="addSort"
        >
          <DropdownItem
            v-for="field in availableFields"
            :key="field.id"
            :name="field.name"
            :value="field.id"
            :icon="$registry.get('field', field.type).iconClass"
          ></DropdownItem>
        </Dropdown>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useNuxtApp } from '#imports'
import ViewSortOrder from '@baserow/modules/database/components/view/ViewSortOrder'
import { DEFAULT_SORT_TYPE_KEY } from '@baserow/modules/database/constants'

/**
 * Edits the sorts of a database view block. They are stored in the block,
 * not in the view, so the form only reports the new list.
 */
const props = defineProps({
  sorts: { type: Array, required: true },
  // Every field of the table the reader can see.
  fields: { type: Array, required: true },
  readOnly: { type: Boolean, default: false },
})
const emit = defineEmits(['update'])

const { $registry } = useNuxtApp()
const addToggle = ref(null)
const addDropdown = ref(null)

const sortableFields = computed(() =>
  props.fields.filter((field) =>
    $registry.get('field', field.type).getCanSortInView(field)
  )
)
const usedFields = computed(() => new Set(props.sorts.map((s) => s.field)))
const availableFields = computed(() =>
  sortableFields.value.filter((field) => !usedFields.value.has(field.id))
)

function getField(id) {
  return sortableFields.value.find((field) => field.id === id)
}

function getSortTypes(field) {
  return $registry.get('field', field.type).getSortTypes(field)
}

// Falls back to the default type when the field's type no longer has it.
function sortType(sort) {
  const types = getSortTypes(getField(sort.field))
  return sort.type in types ? sort.type : DEFAULT_SORT_TYPE_KEY
}

function addSort(fieldId) {
  addDropdown.value.hide()
  emit('update', [
    ...props.sorts,
    { field: fieldId, order: 'ASC', type: DEFAULT_SORT_TYPE_KEY },
  ])
}

function updateSort(index, values) {
  const sorts = props.sorts.slice()
  const sort = { ...sorts[index], ...values }
  // Another field may not have the sort type of the previous one.
  if (values.field) sort.type = sortType(sort)
  sorts[index] = sort
  emit('update', sorts)
}

function orderSorts(fieldIds) {
  emit(
    'update',
    fieldIds.map((id) => props.sorts.find((sort) => sort.field === id))
  )
}

function deleteSort(index) {
  emit(
    'update',
    props.sorts.filter((_, i) => i !== index)
  )
}
</script>
