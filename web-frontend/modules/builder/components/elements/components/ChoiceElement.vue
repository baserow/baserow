<template>
  <ABFormGroup
    :label="labelResolved"
    :label-id="selectOnlyDropdown ? labelId : undefined"
    :label-format="element.label?.format"
    :required="element.required"
    :error-message="displayFormDataError ? $t('error.requiredField') : ''"
    :error-id="selectOnlyDropdown ? errorId : undefined"
    :style="getStyleOverride('input')"
  >
    <ABDropdown
      v-if="element.show_as_dropdown"
      :model-value="inputValue"
      class="choice-element"
      :placeholder="
        canHaveOptions ? placeholderResolved : $t('choiceElement.addOptions')
      "
      :show-search="element.show_search ?? false"
      :multiple="element.multiple"
      :clearable="!element.multiple && !element.required"
      :select-only="selectOnlyDropdown"
      :label-id="labelResolved ? labelId : undefined"
      :accessible-label="placeholderResolved || $t('elementType.choice')"
      :required="element.required"
      :error-id="displayFormDataError ? errorId : undefined"
      @hide="onFormElementTouch"
      @update:model-value="onSelectionChange"
    >
      <!--
      -- The selected option(s) are rendered here rather than by the dropdown
      -- itself, so that a markdown name doesn't show its raw syntax once
      -- selected.
      -->
      <template #value>
        <span class="ab-dropdown__selected-text">
          <template
            v-for="(option, index) in selectedOptions"
            :key="`${index}-${option.value}`"
          >
            <template v-if="index > 0">, </template>
            <ABFormattedText
              :value="optionLabel(option)"
              :format="option.nameFormat"
              profile="inline"
              :allow-links="false"
            />
          </template>
        </span>
      </template>
      <ABDropdownItem
        v-for="option in optionsResolved"
        :key="option.id"
        :name="optionLabel(option)"
        :value="option.value"
        :disabled="workflowActionsInProgress"
      >
        <span
          class="ab-dropdownitem__item-name-text"
          :title="optionLabel(option)"
        >
          <ABFormattedText
            :value="optionLabel(option)"
            :format="option.nameFormat"
            profile="inline"
            :allow-links="false"
          />
        </span>
      </ABDropdownItem>
    </ABDropdown>
    <template v-else>
      <template v-if="canHaveOptions">
        <template v-if="element.multiple">
          <ABCheckbox
            v-for="option in optionsResolved"
            :key="option.id"
            :read-only="isEditMode"
            :disabled="workflowActionsInProgress"
            :error="displayFormDataError"
            :model-value="inputValue.includes(option.value)"
            @update:model-value="onOptionChange(option, $event)"
          >
            <ABFormattedText
              :value="optionLabel(option)"
              :format="option.nameFormat"
              profile="inline"
              :allow-links="false"
            />
          </ABCheckbox>
        </template>
        <template v-else>
          <ABRadio
            v-for="option in optionsResolved"
            :key="option.id"
            :read-only="isEditMode"
            :disabled="workflowActionsInProgress"
            :error="displayFormDataError"
            :model-value="option.value === inputValue"
            @update:model-value="onOptionChange(option, $event)"
          >
            <ABFormattedText
              :value="optionLabel(option)"
              :format="option.nameFormat"
              profile="inline"
              :allow-links="false"
            />
          </ABRadio>
        </template>
      </template>
      <template v-else>{{ $t('choiceElement.addOptions') }}</template>
    </template>
  </ABFormGroup>
</template>

<script>
import { useId } from 'vue'

import _ from 'lodash'
import changeableFormElement from '@baserow/modules/builder/mixins/changeableFormElement'
import { ensureString } from '@baserow/modules/core/utils/validator'

export default {
  name: 'ChoiceElement',
  mixins: [changeableFormElement],
  props: {
    /**
     * @type {Object}
     * @property {string} label - The label displayed above the choice element
     * @property {string} default_value - The default value selected
     * @property {string} placeholder - The placeholder value of the choice element
     * @property {boolean} required - If the element is required for form submission
     * @property {boolean} multiple - If the choice element allows multiple selections
     * @property {boolean} show_as_dropdown - If the choice element should be displayed as a dropdown
     * @property {boolean} show_search - If the dropdown allows searching its options
     * @property {Array} options - The options of the choice element
     * @property {string} option_type - The type of the options
     * @property {Object} formula_name - The formula for the name of the options
     * @property {Object} formula_value - The formula for the value of the options
     */
    element: {
      type: Object,
      required: true,
    },
  },
  setup() {
    const id = useId()
    return { labelId: `choice-${id}-label`, errorId: `choice-${id}-error` }
  },
  computed: {
    selectOnlyDropdown() {
      return (
        this.element.show_as_dropdown &&
        !this.element.multiple &&
        !this.element.show_search
      )
    },
    labelResolved() {
      return ensureString(this.resolveFormula(this.element.label))
    },
    placeholderResolved() {
      return ensureString(this.resolveFormula(this.element.placeholder))
    },
    canHaveOptions() {
      return !this.elementIsInError
    },
    optionsResolved() {
      return this.elementType.getOptionsResolved(
        this.element,
        this.applicationContext
      )
    },
    /**
     * The resolved options matching the current value(s), for the closed
     * dropdown.
     */
    selectedOptions() {
      const selectedValues = Array.isArray(this.inputValue)
        ? this.inputValue
        : [this.inputValue]
      return this.optionsResolved.filter((option) =>
        selectedValues.includes(option.value)
      )
    },
  },
  watch: {
    'element.multiple'() {
      this.setFormData(this.resolvedDefaultValue)
    },
    /**
     * The options can change after a value was chosen, for instance when
     * their formulas read an earlier form element. A value that is not among
     * them anymore goes back to the default value, and the validity is
     * computed again as it depends on the options. A multiple choice only
     * loses the values that are gone, and goes back to the default value when
     * none of its values is left.
     */
    optionsResolved(newOptions, oldOptions) {
      if (_.isEqual(newOptions, oldOptions)) {
        return
      }
      const optionValues = newOptions.map(({ value }) => value)
      const isOffered = (value) =>
        _.isNil(value) || optionValues.includes(value)
      let newValue = this.inputValue
      if (Array.isArray(newValue)) {
        const offeredValues = newValue.filter(isOffered)
        if (offeredValues.length < newValue.length) {
          newValue = offeredValues.length
            ? offeredValues
            : this.resolvedDefaultValue
        }
      } else if (!isOffered(newValue)) {
        newValue = this.resolvedDefaultValue
      }
      this.setFormData(newValue)
    },
  },
  methods: {
    /**
     * The text shown for an option: its resolved name, or its value when the
     * name is empty.
     */
    optionLabel(option) {
      return option.name || (option.value ? `${option.value}` : '')
    },
    onOptionChange(option, value) {
      let newValue = this.inputValue
      if (value) {
        if (this.element.multiple) {
          newValue = [...this.inputValue, option.value]
        } else {
          newValue = option.value
        }
      } else if (this.element.multiple) {
        newValue = this.inputValue.filter((v) => v !== option.value)
      }
      return this.onSelectionChange(newValue)
    },
  },
}
</script>
