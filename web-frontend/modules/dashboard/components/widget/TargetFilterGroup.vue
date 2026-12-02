<template>
  <LocalBaserowTableServiceConditionalForm
    ref="form"
    :model-value="localGroup.filters"
    :filter-groups="localGroup.filter_groups"
    :filter-type="localGroup.filter_type"
    :fields="selectableFields"
    :allowed-filter-types="allowedFilterTypes"
    :default-filter-value="defaultFilterValue"
    :read-only="readOnly"
    :show-empty-state="false"
    @update:model-value="update('filters', $event)"
    @update:filter-groups="update('filter_groups', $event)"
    @update:filter-type="update('filter_type', $event)"
  >
    <template v-if="chooseFirstField" #actions="{ addFilter }">
      <Dropdown
        v-if="selectableFields.length"
        :model-value="null"
        :placeholder="conditionOptions.chooseFieldLabel"
        :aria-label="conditionOptions.chooseFieldLabel"
        @update:model-value="addFilter({ field: $event })"
      >
        <DropdownItem
          v-for="field in selectableFields"
          :key="field.id"
          :name="field.name"
          :value="field"
        />
      </Dropdown>
      <p v-else>{{ conditionOptions.noFieldsLabel }}</p>
    </template>
  </LocalBaserowTableServiceConditionalForm>
</template>

<script setup>
import LocalBaserowTableServiceConditionalForm from '@baserow/modules/integrations/localBaserow/components/services/LocalBaserowTableServiceConditionalForm'
import DashboardFormulaInput from '@baserow/modules/dashboard/components/DashboardFormulaInput'
import { hasCompatibleFilterTypes } from '@baserow/modules/database/utils/field'

const props = defineProps({
  group: { type: Object, required: true },
  fields: { type: Array, required: true },
  dashboard: { type: Object, required: true },
  owner: { type: Object, default: null },
  whenEmpty: { type: Boolean, default: false },
  readOnly: { type: Boolean, default: false },
})
const emit = defineEmits(['update'])
const { $registry } = useNuxtApp()
const conditionOptions = computed(() =>
  props.owner
    ? $registry
        .get('dashboardWidget', props.owner.type)
        .getTargetConditionOptions(props.whenEmpty)
    : {}
)
const allowedFilterTypes = computed(() =>
  props.readOnly ? null : conditionOptions.value.filterTypes
)
const selectableFields = computed(() =>
  allowedFilterTypes.value
    ? props.fields.filter((field) =>
        hasCompatibleFilterTypes(field, allowedFilterTypes.value)
      )
    : props.fields
)
const defaultFilterValue = computed(() =>
  conditionOptions.value.useWidgetValue
    ? { formula: `get('widget_data.${props.owner.id}')`, mode: 'simple' }
    : { formula: '', mode: 'raw' }
)
const form = ref(null)
const storePrefix = inject('storePrefix', ref(''))
const localGroup = ref(props.group)
const chooseFirstField = computed(
  () =>
    !props.readOnly &&
    conditionOptions.value.chooseFieldLabel &&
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
  computed(() =>
    conditionOptions.value.useWidgetValue || (props.readOnly && props.owner)
      ? ['widget_data']
      : []
  )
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
    chooseFirstField.value ||
    !form.value?.getFirstCompatibleField(selectableFields.value)
  )
    return
  form.value.addFilter()
}
defineExpose({ addFirstFilter })
</script>
