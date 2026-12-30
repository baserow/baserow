<template>
  <button
    :aria-labelledby="
      $slots.default || $attrs['aria-label'] ? undefined : formLabelId
    "
    v-bind="$attrs"
    type="button"
    class="switch"
    :class="classNames"
    :role="indeterminate ? 'checkbox' : $attrs.role || 'switch'"
    :aria-checked="indeterminate ? 'mixed' : currentValue"
    :aria-disabled="disabled || $attrs['aria-disabled']"
    :tabindex="disabled ? -1 : $attrs.tabindex"
    @keydown.enter.stop
    @keydown.space.stop
    @click="click"
  >
    <span v-if="$slots.default" class="switch__label"><slot /></span>
  </button>
</template>

<script>
import { useFormLabelId } from '@baserow/modules/core/composables/useFormControl'

export default {
  name: 'SwitchInput',
  inheritAttrs: false,
  props: {
    /**
     * The model value of the switch in Vue 3 style.
     */
    modelValue: {
      type: [Boolean, Number],
      required: false,
      default: undefined,
    },
    /**
     * The value of the switch.
     */
    value: {
      type: [Boolean, Number],
      required: false,
      default: undefined,
    },
    /**
     * The size of the switch.
     */
    small: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * Whether the switch is disabled.
     */
    disabled: {
      type: Boolean,
      required: false,
      default: false,
    },
    color: {
      type: String,
      required: false,
      validator: function (value) {
        return ['green', 'neutral'].includes(value)
      },
      default: 'green',
    },
  },
  emits: ['input', 'update:modelValue', 'click'],
  setup() {
    return { formLabelId: useFormLabelId() }
  },
  computed: {
    currentValue() {
      return this.modelValue !== undefined ? this.modelValue : this.value
    },
    indeterminate() {
      // Partial permissions use a number. Only a checkbox supports "mixed".
      return typeof this.currentValue !== 'boolean'
    },
    classNames() {
      return {
        'switch--small': this.small,
        'switch--disabled': this.disabled,
        'switch--active': this.currentValue,
        'switch--indeterminate': this.indeterminate,
        [`switch--color-${this.color}`]: true,
      }
    },
  },
  methods: {
    click(event) {
      if (!this.disabled) {
        const value = !this.currentValue
        this.$emit('update:modelValue', value)
        this.$emit('input', value)
      }
      // Locked features still open an explanation via @click or a parent.
      this.$emit('click', event)
    },
  },
}
</script>
