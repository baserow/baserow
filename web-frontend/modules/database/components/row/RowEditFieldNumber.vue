<template>
  <FormGroup :error="touched && !valid">
    <FormInput
      ref="input"
      :value="editing ? copy : formattedValue"
      size="large"
      :error="touched && !valid"
      :disabled="readOnly"
      @keydown.enter="onEnter"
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
import {
  formatDecimalNumber,
  parseNumberEdit,
} from '@baserow/modules/database/utils/number'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import rowEditFieldInput from '@baserow/modules/database/mixins/rowEditFieldInput'
import numberField from '@baserow/modules/database/mixins/numberField'

export default {
  mixins: [rowEditField, rowEditFieldInput, numberField],
  emits: ['input', 'update'],
  watch: {
    'row.id'() {
      // The modal reuses this editor even when both rows have the same value.
      this.editing = false
      this.initCopy(this.value)
    },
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
    onEnter(event) {
      if (event.isComposing) {
        return
      }
      // A form can submit the old value before keyup commits this edit.
      event.preventDefault()
      this.$refs.input.blur()
    },
    initCopy(value) {
      this.copy = this.prepareCopy(value)
      this.formattedValue = formatDecimalNumber(this.field, value)
    },
    prepareValue(copy) {
      return parseNumberEdit(this.field, copy)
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
