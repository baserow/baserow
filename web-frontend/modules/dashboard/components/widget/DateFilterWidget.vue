<template>
  <FilterWidgetFormGroup :widget="widget" :store-prefix="storePrefix">
    <component
      :is="widget.mode === 'range' ? DateRangeFilterInput : DateFilterInput"
      v-model="value"
      :date-format="widget.date_format"
      class="dashboard-filter-widget__input"
      :class="{ 'dashboard-filter-widget__input--active': value }"
    >
      <template #suffix><slot name="actions" /></template>
    </component>
  </FilterWidgetFormGroup>
</template>

<script setup>
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'
import DateRangeFilterInput from '@baserow/modules/dashboard/components/widget/DateRangeFilterInput'
import FilterWidgetFormGroup from '@baserow/modules/dashboard/components/widget/FilterWidgetFormGroup'
import { useFilterWidgetValue } from '@baserow/modules/dashboard/composables/useFilterWidgetValue'

const props = defineProps({
  widget: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})
const value = useFilterWidgetValue(props)
</script>
