<template>
  <FilterWidgetSettings v-bind="$props">
    <FormGroup
      small-label
      required
      :label="$t('textFilterWidget.filterType')"
      class="margin-bottom-2"
    >
      <SegmentControl
        :segments="[
          { label: $t('dateFilterWidget.date') },
          { label: $t('dateFilterWidget.range') },
        ]"
        :active-index="widget.mode === 'range' ? 1 : 0"
        @update:active-index="changeMode($event === 1 ? 'range' : 'date')"
      />
    </FormGroup>
    <FormGroup
      small-label
      required
      :label="$t('fieldDateSubForm.dateFormatLabel')"
      class="margin-bottom-2"
    >
      <DateFormatDropdown
        :model-value="widget.date_format || 'ISO'"
        @update:model-value="updateSetting('date_format', $event)"
      />
    </FormGroup>
    <FormGroup
      small-label
      required
      :label="$t('textFilterWidget.defaultValue')"
      class="margin-bottom-2"
    >
      <component
        :is="widget.mode === 'range' ? DateRangeFilterInput : DateFilterInput"
        :key="widget.id"
        :model-value="defaultValue"
        :date-format="widget.date_format"
        @update:model-value="saveDefault"
      />
    </FormGroup>
  </FilterWidgetSettings>
</template>

<script setup>
import DateFormatDropdown from '@baserow/modules/database/components/field/DateFormatDropdown'
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'
import DateRangeFilterInput from '@baserow/modules/dashboard/components/widget/DateRangeFilterInput'
import { convertDateFilterValue } from '@baserow/modules/dashboard/utils/widgetFilters'
import FilterWidgetSettings from '@baserow/modules/dashboard/components/widget/FilterWidgetSettings'
import { useFilterWidgetSettings } from '@baserow/modules/dashboard/composables/useFilterWidgetSettings'

const props = defineProps({
  widget: { type: Object, required: true },
  dashboard: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
})
const { updateSetting, updateSettings } = useFilterWidgetSettings(props)
const { $registry } = useNuxtApp()
const defaultValue = computed(() =>
  $registry
    .get('dashboardWidget', props.widget.type)
    .getDefaultValue(props.widget)
)

function saveDefault(value) {
  if (props.widget.mode === 'range') {
    return updateSettings({
      default_value: value.start || null,
      default_end_date: value.end || null,
    })
  }
  return updateSetting('default_value', value || null)
}

function changeMode(mode) {
  const converted = convertDateFilterValue(defaultValue.value, mode)
  return updateSettings({
    mode,
    default_value: (mode === 'range' ? converted.start : converted) || null,
    default_end_date: converted.end || null,
  })
}
</script>
