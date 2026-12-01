<template>
  <FilterWidgetSettings v-bind="$props">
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
      <DateFilterInput
        :key="widget.id"
        :model-value="widget.default_value"
        :date-format="widget.date_format"
        @update:model-value="updateSetting('default_value', $event || null)"
      />
    </FormGroup>
  </FilterWidgetSettings>
</template>

<script setup>
import DateFormatDropdown from '@baserow/modules/database/components/field/DateFormatDropdown'
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'
import FilterWidgetSettings from '@baserow/modules/dashboard/components/widget/FilterWidgetSettings'
import { useFilterWidgetSettings } from '@baserow/modules/dashboard/composables/useFilterWidgetSettings'

const props = defineProps({
  widget: { type: Object, required: true },
  dashboard: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
})
const { updateSetting } = useFilterWidgetSettings(props)
</script>
