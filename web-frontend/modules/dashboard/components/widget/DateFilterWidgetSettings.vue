<template>
  <FilterWidgetSettings v-bind="$props">
    <FormGroup
      small-label
      :label="$t('textFilterWidget.defaultValue')"
      class="margin-bottom-2"
    >
      <DateFilterInput
        :key="widget.id"
        :model-value="widget.default_value"
        @update:model-value="updateSetting('default_value', $event || null)"
      />
    </FormGroup>
  </FilterWidgetSettings>
</template>

<script setup>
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
