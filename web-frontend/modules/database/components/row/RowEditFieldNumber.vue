<template>
  <FormGroup :error="touched && !valid">
    <FormInput
      ref="input"
      :value="editing ? copy : formattedValue"
      size="large"
      :error="touched && !valid"
      :disabled="readOnly"
      @keyup.enter="$refs.input.blur()"
      @focus="select()"
      @blur="unselect()"
      @input="handleInput"
    />

    <template #error>
      <span v-show="touched && !valid">
        {{ error }}
      </span>
    </template>
  </FormGroup>
</template>

<script>
import { escapeRegExp } from '@baserow/modules/core/utils/string'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import rowEditFieldInput from '@baserow/modules/database/mixins/rowEditFieldInput'
import numberField from '@baserow/modules/database/mixins/numberField'

export default {
  mixins: [rowEditField, rowEditFieldInput, numberField],
  emits: ['input', 'update'],
  computed: {
    // The shared parser is deliberately forgiving for imports. Reject malformed
    // edits before it can strip characters or turn a non-empty draft into null.
    numberPattern() {
      const {
        numberPrefix,
        numberSuffix,
        allowNegative,
        decimalSeparator,
        thousandSeparator,
      } = this.getNumberFormatOptions(this.field)
      const prefix = escapeRegExp(numberPrefix)
      const suffix = escapeRegExp(numberSuffix)
      const decimal = escapeRegExp(decimalSeparator)
      const group = escapeRegExp(thousandSeparator)
      const integer = group ? `\\d{1,3}(?:${group}\\d{3})+|\\d+` : '\\d+'
      const sign = allowNegative ? '-?' : ''
      const amount = `(?:${integer})(?:${decimal}\\d*)?|${decimal}\\d+`
      return new RegExp(`^${sign}(?:${prefix})?(?:${amount})(?:${suffix})?$`)
    },
  },
  watch: {
    field: {
      immediate: true,
      handler() {
        this.initCopy(this.value)
      },
    },
    value: {
      handler(newValue) {
        this.initCopy(newValue)
      },
    },
  },
  methods: {
    initCopy(value) {
      this.copy = this.prepareCopy(value ?? '')
      this.updateFormattedValue(this.field, this.copy ?? '')
    },
    getError() {
      const value = this.editing ? this.prepareValue(this.copy) : this.value
      if (
        this.editing &&
        this.copy !== '' &&
        (value === null || !this.numberPattern.test(this.copy))
      ) {
        return this.$t('fieldErrors.invalidNumber')
      }
      return this.getValidationError(value)
    },
    save() {
      if (this.readOnly) {
        return
      }
      const value = this.prepareValue(this.copy)
      this.initCopy(value)
      // Stored decimals may be strings or numbers, while the editor returns
      // a BigNumber. Compare values, not object identity or display strings.
      const unchanged =
        value === null
          ? this.value == null || this.value === ''
          : value.eq(this.value)
      if (!unchanged) {
        this.$emit('update', value, this.value)
      }
    },
    handleInput(newCopy) {
      this.copy = newCopy
      this.$emit('input', this.copy)
    },
  },
}
</script>
