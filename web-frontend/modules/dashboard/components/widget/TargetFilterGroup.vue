<template>
  <LocalBaserowTableServiceConditionalForm
    ref="form"
    :model-value="localGroup.filters"
    :filter-groups="localGroup.filter_groups"
    :filter-type="localGroup.filter_type"
    :fields="selectableFields"
    :allowed-filter-types="isDateFilter ? dateFilterTypes : null"
    :default-filter-value="defaultFilterValue"
    :read-only="readOnly"
    :show-empty-state="false"
    @update:model-value="update('filters', $event)"
    @update:filter-groups="update('filter_groups', $event)"
    @update:filter-type="update('filter_type', $event)"
  >
    <template v-if="chooseFirstDateField" #actions="{ addFilter }">
      <Dropdown
        v-if="selectableFields.length"
        :model-value="null"
        :placeholder="$t('dateFilterWidget.chooseDateField')"
        :aria-label="$t('dateFilterWidget.chooseDateField')"
        @update:model-value="addFilter({ field: $event })"
      >
        <DropdownItem
          v-for="field in selectableFields"
          :key="field.id"
          :name="field.name"
          :value="field"
        />
      </Dropdown>
      <p v-else>{{ $t('dateFilterWidget.noDateFields') }}</p>
    </template>
  </LocalBaserowTableServiceConditionalForm>
</template>

<script setup>
import LocalBaserowTableServiceConditionalForm from '@baserow/modules/integrations/localBaserow/components/services/LocalBaserowTableServiceConditionalForm'
import DashboardFormulaInput from '@baserow/modules/dashboard/components/DashboardFormulaInput'

const props = defineProps({
  group: { type: Object, required: true },
  fields: { type: Array, required: true },
  dashboard: { type: Object, required: true },
  owner: { type: Object, default: null },
  readOnly: { type: Boolean, default: false },
})
const emit = defineEmits(['update'])
const { $registry } = useNuxtApp()
const dateFilterTypes = [
  'date_is',
  'date_is_not',
  'date_is_before',
  'date_is_on_or_before',
  'date_is_after',
  'date_is_on_or_after',
]
const isDateFilter = computed(
  () => props.owner?.type === 'date_filter' && !props.readOnly
)
const selectableFields = computed(() =>
  isDateFilter.value
    ? props.fields.filter((field) =>
        $registry.get('viewFilter', 'date_is').fieldIsCompatible(field)
      )
    : props.fields
)
const defaultFilterValue = computed(() =>
  props.owner
    ? { formula: `get('widget_data.${props.owner.id}')`, mode: 'simple' }
    : { formula: '', mode: 'raw' }
)
const form = ref(null)
const storePrefix = inject('storePrefix', ref(''))
const localGroup = ref(props.group)
const chooseFirstDateField = computed(
  () =>
    isDateFilter.value &&
    !localGroup.value.filters.length &&
    !localGroup.value.filter_groups?.length
)
watch(
  () => props.group,
  (group) => {
    localGroup.value = group
  },
  { deep: true }
)
provide('formulaComponent', DashboardFormulaInput)
provide(
  'dataProvidersAllowed',
  computed(() => (props.owner ? ['widget_data'] : []))
)
provide(
  'dashboardFormulaContext',
  computed(() => ({
    dashboard: props.dashboard,
    storePrefix: storePrefix.value,
    owningWidgetId: props.owner?.id,
  }))
)
let updatePending = false
const flushUpdate = () => {
  if (!updatePending) return
  updatePending = false
  emit('update', localGroup.value)
}
// Switching cases unmounts the editor; keep its last edit before leaving.
onBeforeUnmount(flushUpdate)
/** Save related condition/group changes together before the server remaps group IDs. */
const update = (key, value) => {
  if (props.readOnly) return
  localGroup.value = { ...localGroup.value, [key]: value }
  if (updatePending) return
  updatePending = true
  nextTick(flushUpdate)
}
/** Add one condition on the first field it can filter, if there is one. */
function addFirstFilter() {
  if (
    props.readOnly ||
    chooseFirstDateField.value ||
    !form.value?.getFirstCompatibleField(selectableFields.value)
  )
    return
  form.value.addFilter()
}
defineExpose({ addFirstFilter })
</script>
