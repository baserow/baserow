<template>
  <ABFormGroup
    :label="resolvedLabel"
    :label-format="element.label?.format"
    :error-message="errorMessage"
    :autocomplete="isEditMode ? 'off' : ''"
    :required="element.required"
    :style="getStyleOverride('input')"
  >
    <ABInput
      v-model="computedValue"
      :placeholder="resolvedPlaceholder"
      @blur="onBlur"
    />
  </ABFormGroup>
</template>

<script>
import formElement from '@baserow/modules/builder/mixins/formElement'
import { ensureString } from '@baserow/modules/core/utils/validator'
import {
  DURATION_FORMATS,
  formatDurationValue,
} from '@baserow/modules/core/utils/duration'

export default {
  name: 'DurationInputElement',
  mixins: [formElement],
  props: {
    /**
     * @type {Object}
     * @property {Object} default_value - The duration input's default value.
     * @property {boolean} required - Whether the duration input is required.
     * @property {Object} placeholder - The duration input's placeholder value.
     * @property {string} duration_format - The format of the duration.
     */
    element: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      internalValue: '',
    }
  },
  computed: {
    // The text in the input. Form data (inputValue) holds the parsed value.
    computedValue: {
      get() {
        return this.internalValue
      },
      set(newValue) {
        this.inputValue = this.fromInternalValue(newValue)
        this.internalValue = newValue
        this.onFormElementEdit()
      },
    },
    durationFormat() {
      return this.elementType.getDurationFormat(this.element)
    },
    resolvedLabel() {
      return ensureString(this.resolveFormula(this.element.label))
    },
    // Without a placeholder, show an example duration rather than the format
    // notation, which visitors would not know.
    resolvedPlaceholder() {
      return (
        ensureString(this.resolveFormula(this.element.placeholder)) ||
        DURATION_FORMATS.get(this.durationFormat).example
      )
    },
  },
  watch: {
    inputValue: {
      handler(newValue) {
        // The value changed from outside (default value, form reset).
        if (this.fromInternalValue(this.internalValue) !== newValue) {
          this.internalValue = this.toInternalValue(newValue)
        }
      },
      immediate: true,
    },
    durationFormat() {
      this.internalValue = this.toInternalValue(this.inputValue)
    },
  },
  methods: {
    toInternalValue(value) {
      return Number.isFinite(value)
        ? formatDurationValue(value, this.durationFormat)
        : ensureString(value)
    },
    fromInternalValue(value) {
      return this.elementType.parseInputValue(this.element, value)
    },
    onBlur() {
      this.onFormElementTouch()
      if (Number.isFinite(this.inputValue)) {
        this.internalValue = this.toInternalValue(this.inputValue)
      }
    },
    getErrorMessage() {
      const value = this.inputValue
      if (value === null || value === undefined || value === '') {
        return this.$t('error.requiredField')
      }
      if (Number.isFinite(value)) {
        return this.$t('durationInputElementForm.overflowDurationError')
      }
      return this.$t('durationInputElementForm.invalidDurationError', {
        example: DURATION_FORMATS.get(this.durationFormat).example,
      })
    },
  },
}
</script>
