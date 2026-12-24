<template>
  <label class="checkbox" :class="classNames">
    <input
      :id="inputId"
      ref="nativeInput"
      v-pre-hydration-input
      class="checkbox__native"
      type="checkbox"
      :checked="currentValue"
      :disabled="disabled"
      :aria-checked="indeterminate ? 'mixed' : undefined"
      :aria-label="ariaLabel"
      @change="onChange"
    />
    <div class="checkbox__button">
      <svg
        v-show="currentValue && !indeterminate"
        class="checkbox__tick"
        xmlns="http://www.w3.org/2000/svg"
        width="9"
        height="8"
        viewBox="0 0 9 8"
        fill="none"
      >
        <g :clip-path="`url(#${clipPathId})`">
          <path
            d="M1.5179 4.4821L3.18211 6.18211L7.42475 2.15368"
            stroke="white"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </g>
        <defs>
          <clipPath :id="clipPathId">
            <rect
              width="8"
              height="8"
              fill="white"
              transform="translate(0.5)"
            />
          </clipPath>
        </defs>
      </svg>
      <svg
        v-show="indeterminate"
        class="checkbox__tick-indeterminate"
        xmlns="http://www.w3.org/2000/svg"
        width="8"
        height="8"
        viewBox="0 0 8 8"
        fill="none"
      >
        <path
          d="M1.5 4L6.5 4"
          stroke="white"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    </div>
    <span v-if="hasSlot" class="checkbox__label">
      <slot></slot>
    </span>
  </label>
</template>

<script>
import { useId } from 'vue'
import preHydrationInput from '@baserow/modules/core/directives/preHydrationInput'

export default {
  name: 'Checkbox',
  directives: { preHydrationInput },
  props: {
    /**
     * The model value of the textarea in Vue 3 style.
     */
    modelValue: {
      type: Boolean,
      required: false,
      default: undefined,
    },
    /**
     * The model value of the textarea in Vue 2 style.
     */
    checked: {
      type: Boolean,
      required: false,
      default: undefined,
    },
    /**
     * Whether the checkbox is disabled.
     */
    disabled: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * Whether the checkbox is in error state.
     */
    error: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * Whether the checkbox is in indeterminate state
     */
    indeterminate: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * The accessible name of the native input, for a checkbox without a
     * visible label.
     */
    ariaLabel: {
      type: String,
      required: false,
      default: null,
    },
    /**
     * The size of the button.
     */
    size: {
      required: false,
      type: String,
      default: 'regular',
      validator(value) {
        return ['small', 'regular'].includes(value)
      },
    },
  },
  emits: ['update:modelValue', 'input'],
  setup() {
    const uniqClipId = useId()
    return { uniqClipId }
  },
  computed: {
    currentValue() {
      return this.modelValue !== undefined ? this.modelValue : this.checked
    },
    inputId() {
      return `checkbox${this.uniqClipId}`
    },
    /**
     * The `clip-path` IDs are expected to be unique in the DOM. If we have
     * multiple checkboxes on the same page, and IDs are re-used, this can
     * lead the rendering issues where the svg isn't draw properly.
     */
    clipPathId() {
      return `clip${this.uniqClipId}`
    },
    classNames() {
      return {
        'checkbox--disabled': this.disabled,
        'checkbox--checked': this.currentValue,
        'checkbox--indeterminate': this.indeterminate,
        'checkbox--error': this.error,
        'checkbox--small': this.size === 'small',
      }
    },
    hasSlot() {
      return !!this.$slots.default
    },
  },
  mounted() {
    this.syncNativeInput()
  },
  updated() {
    this.syncNativeInput()
  },
  methods: {
    onChange(event) {
      if (this.disabled) return

      const value = event.target.checked
      this.$emit('update:modelValue', value)
      this.$emit('input', value)
    },
    syncNativeInput() {
      if (this.$refs.nativeInput) {
        this.$refs.nativeInput.indeterminate = this.indeterminate
      }
    },
  },
}
</script>
