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
    <FormGroup
      v-if="widget.mode !== 'dropdown'"
      small-label
      :label="$t('textFilterWidget.inputFormat')"
      class="margin-bottom-2"
      required
    >
      <SegmentControl
        :segments="[
          { label: $t('textFilterWidget.textInputFormat') },
          { label: $t('textFilterWidget.numberInputFormat') },
        ]"
        :active-index="numberInput ? 1 : 0"
        @update:active-index="
          updateSetting('input_format', $event === 1 ? 'number' : 'text')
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
      :error-message="
        defaultValueError ? $t('textFilterWidget.invalidNumber') : ''
      "
      :helper-text="
        numberInput && defaultValueCleared && defaultValue === ''
          ? $t('textFilterWidget.numberDefaultCleared')
          : null
      "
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
        :key="numberInput"
        :model-value="defaultValueDraft ?? defaultValue"
        :error="defaultValueError"
        :placeholder="$t('textFilterWidget.defaultValuePlaceholder')"
        :maxlength="numberInput ? TEXT_FILTER_MAX_VALUE_LENGTH : null"
        @update:model-value="updateDefaultDraft"
        @blur="updateInputDefault($event.target.value)"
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
import {
  getTextFilterDefaultValue,
  isTextFilterNumberInput,
  normalizeTextFilterNumber,
  TEXT_FILTER_MAX_VALUE_LENGTH,
} from '@baserow/modules/dashboard/utils/widgetFilters'

const props = defineProps({
  widget: { type: Object, required: true },
  dashboard: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
})
const { optionState, options } = useWidgetOptions(props)
const numberInput = computed(() => isTextFilterNumberInput(props.widget))
const defaultValue = computed(() => getTextFilterDefaultValue(props.widget))
const defaultValueDraft = ref(null)
const defaultValueError = ref(false)
const defaultValueCleared = ref(false)
watch([() => props.widget.id, numberInput, defaultValue], () => {
  defaultValueDraft.value = null
  defaultValueError.value = false
  defaultValueCleared.value = false
})
const hasDefaultValue = computed(() => defaultValue.value.length > 0)
const defaultValueLabel = computed(() =>
  Array.isArray(defaultValue.value)
    ? defaultValue.value.join(', ')
    : defaultValue.value
)

function updateDefaultDraft(value) {
  if (!numberInput.value) return
  defaultValueDraft.value = value
  defaultValueError.value = false
  defaultValueCleared.value = false
}

function updateInputDefault(value) {
  const normalized = numberInput.value
    ? normalizeTextFilterNumber(value)
    : value
  defaultValueError.value = normalized === null
  defaultValueCleared.value = false
  if (normalized === null) return
  defaultValueDraft.value = null
  return updateSetting('default_value', normalized)
}

const { updateSettings } = useFilterWidgetSettings(props)
async function updateSetting(field, value) {
  if (isEqual(value, props.widget[field])) return
  const widgetId = props.widget.id
  const values = { [field]: value }
  let clearedInvalidDefault = false
  if (field === 'options') {
    values.default_value = props.widget.multiple ? [] : ''
  } else if (['mode', 'multiple', 'input_format'].includes(field)) {
    const nextWidget = { ...props.widget, ...values }
    values.default_value = getTextFilterDefaultValue(nextWidget)
    clearedInvalidDefault =
      isTextFilterNumberInput(nextWidget) &&
      values.default_value === '' &&
      getTextFilterDefaultValue({ ...nextWidget, input_format: 'text' }) !== ''
  }
  const saved = await updateSettings(values)
  if (saved && clearedInvalidDefault && props.widget.id === widgetId) {
    defaultValueCleared.value = true
  }
  return saved
}
</script>
