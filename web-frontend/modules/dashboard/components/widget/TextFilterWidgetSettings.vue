<template>
  <FilterWidgetSettings v-bind="$props">
    <FormGroup
      small-label
      :label="$t('textFilterWidget.filterType')"
      class="margin-bottom-2"
      required
    >
      <SegmentControl
        :segments="[
          { label: $t('textFilterWidget.input') },
          { label: $t('textFilterWidget.dropdown') },
        ]"
        :active-index="widget.mode === 'dropdown' ? 1 : 0"
        @update:active-index="
          updateSetting('mode', $event === 1 ? 'dropdown' : 'input')
        "
      />
    </FormGroup>
    <!-- A dropdown shows its options, only a typed value needs a hint. -->
    <FormGroup
      v-if="widget.mode !== 'dropdown'"
      small-label
      :label="$t('textFilterWidget.placeholder')"
      class="margin-bottom-2"
      required
    >
      <FormInput
        :model-value="widget.placeholder"
        :placeholder="$t('textFilterWidget.placeholderPlaceholder')"
        @blur="updateSetting('placeholder', $event.target.value)"
      />
    </FormGroup>
    <FormGroup
      v-if="widget.mode === 'dropdown'"
      small-label
      :label="$t('textFilterWidget.selection')"
      class="margin-bottom-2"
      required
    >
      <SegmentControl
        :segments="[
          { label: $t('textFilterWidget.singleValue') },
          { label: $t('textFilterWidget.multipleValues') },
        ]"
        :active-index="widget.multiple ? 1 : 0"
        @update:active-index="updateSetting('multiple', $event === 1)"
      />
    </FormGroup>
    <FormGroup
      v-if="widget.mode === 'dropdown'"
      small-label
      :label="$t('textFilterWidget.filterValues')"
      :helper-text="$t('textFilterWidget.filterValuesHelp')"
      class="margin-bottom-2"
      required
    >
      <WidgetOptionsInput
        :placeholder="$t('textFilterWidget.filterValuesPlaceholder')"
        :model-value="widget.options || {}"
        @input="updateSetting('options', $event)"
      />
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('textFilterWidget.defaultValue')"
      class="margin-bottom-2"
      required
    >
      <Dropdown
        v-if="widget.mode === 'dropdown'"
        :model-value="defaultValue"
        :multiple="widget.multiple"
        :loading="optionState.loading"
        :placeholder="$t('textFilterWidget.defaultValueNone')"
        :show-footer="hasDefaultValue || optionState.error"
        @update:model-value="updateSetting('default_value', $event)"
      >
        <template v-if="hasDefaultValue" #defaultValue>
          <span class="dropdown__selected-text">{{ defaultValueLabel }}</span>
        </template>
        <DropdownItem
          v-for="option in options"
          :key="option"
          :name="option"
          :value="option"
        />
        <template #emptyState>
          {{
            optionState.error
              ? $t('textFilterWidget.optionsError')
              : $t('dropdown.empty')
          }}
        </template>
        <template #footer>
          <div class="dashboard-text-filter-widget__footer">
            <Button
              v-if="hasDefaultValue"
              type="secondary"
              size="small"
              button-type="button"
              @click="updateSetting('default_value', widget.multiple ? [] : '')"
              >{{ $t('textFilterWidget.clear') }}</Button
            >
          </div>
        </template>
      </Dropdown>
      <FormInput
        v-else
        :model-value="defaultValue"
        :placeholder="$t('textFilterWidget.defaultValuePlaceholder')"
        @blur="updateSetting('default_value', $event.target.value)"
      />
    </FormGroup>
  </FilterWidgetSettings>
</template>

<script setup>
import FilterWidgetSettings from '@baserow/modules/dashboard/components/widget/FilterWidgetSettings'
import { useFilterWidgetSettings } from '@baserow/modules/dashboard/composables/useFilterWidgetSettings'
import isEqual from 'lodash/isEqual'
import { useWidgetOptions } from '@baserow/modules/dashboard/composables/useWidgetOptions'
import WidgetOptionsInput from '@baserow/modules/dashboard/components/widget/WidgetOptionsInput'
import { getTextFilterDefaultValue } from '@baserow/modules/dashboard/utils/widgetFilters'

const props = defineProps({
  widget: { type: Object, required: true },
  dashboard: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
})
const { optionState, options } = useWidgetOptions(props)
const defaultValue = computed(() => getTextFilterDefaultValue(props.widget))
const hasDefaultValue = computed(() => defaultValue.value.length > 0)
const defaultValueLabel = computed(() =>
  Array.isArray(defaultValue.value)
    ? defaultValue.value.join(', ')
    : defaultValue.value
)

const { updateSettings } = useFilterWidgetSettings(props)
function updateSetting(field, value) {
  if (isEqual(value, props.widget[field])) return
  const values = { [field]: value }
  if (field === 'options') {
    values.default_value = props.widget.multiple ? [] : ''
  } else if (field === 'mode' || field === 'multiple') {
    values.default_value = getTextFilterDefaultValue({
      ...props.widget,
      ...values,
    })
  }
  return updateSettings(values)
}
</script>
