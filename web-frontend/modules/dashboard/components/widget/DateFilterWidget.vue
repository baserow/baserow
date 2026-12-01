<template>
  <FilterWidgetFormGroup :widget="widget" :store-prefix="storePrefix">
    <DateFilterInput
      v-model="value"
      :date-format="widget.date_format"
      class="dashboard-filter-widget__input"
      :class="{ 'dashboard-filter-widget__input--active': value }"
    >
      <template #suffix><slot name="actions" /></template>
    </DateFilterInput>
  </FilterWidgetFormGroup>
</template>

<script setup>
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'
import FilterWidgetFormGroup from '@baserow/modules/dashboard/components/widget/FilterWidgetFormGroup'
import { useFilterWidgetValue } from '@baserow/modules/dashboard/composables/useFilterWidgetValue'

const props = defineProps({
  widget: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})
const value = useFilterWidgetValue(props)
</script>
