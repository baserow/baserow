<template>
  <div class="alert" :style="cssWidth" :class="classes">
    <slot name="image" />
    <div class="alert__wrapper">
      <i v-if="loading" class="alert__loading"></i>
      <i
        v-else-if="type !== 'blank'"
        class="alert__icon"
        :class="iconClass"
      ></i>

      <div class="alert__content">
        <div v-if="hasTitleSlot" ref="title" class="alert__title">
          <slot name="title" />
        </div>
        <div v-if="hasDefaultSlot" ref="message" class="alert__message">
          <slot />
        </div>

        <div v-if="hasActionsSlot" class="alert__actions">
          <slot name="actions" />
        </div>
      </div>

      <button
        v-if="closeButton"
        type="button"
        :aria-label="$t('action.close')"
        class="alert__close"
        @click="close"
      >
        <i class="iconoir-xmark"></i>
      </button>
    </div>
  </div>
</template>

<script>
import announceNotification from '@baserow/modules/core/mixins/announceNotification'

export default {
  mixins: [announceNotification],
  props: {
    /** Compact icon and message without the surrounding alert box. */
    appearance: {
      type: String,
      default: 'default',
      validator: (value) => ['default', 'compact'].includes(value),
    },
    /**
     * The type of alert to display
     */
    type: {
      required: false,
      type: String,
      default: 'info-primary',
      validator: function (value) {
        return [
          'info-neutral',
          'info-primary',
          'warning',
          'error',
          'success',
          'blank',
        ].includes(value)
      },
    },
    /**
     * The position of the alert. If not set it will be display in the flow.
     */
    position: {
      required: false,
      type: String,
      default: null,
      validator: function (value) {
        return ['top', 'bottom'].includes(value)
      },
    },
    /**
     * Whether to display a loading spinner or not.
     */
    loading: {
      required: false,
      type: Boolean,
      default: false,
    },
    /**
     * Whether to display a close button or not.
     */
    closeButton: {
      required: false,
      type: Boolean,
      default: false,
    },
    /**
     * The  width of the alert.
     */
    width: {
      required: false,
      type: Number,
      default: null,
    },
  },
  emits: ['close'],
  computed: {
    defaultAnnouncement() {
      // Static hints and warnings are part of the page, not action results.
      return this.isSuccessAlert || this.isErrorAlert ? 'polite' : 'off'
    },
    hasDefaultSlot() {
      return !!this.$slots.default
    },
    hasTitleSlot() {
      return !!this.$slots.title
    },
    hasActionsSlot() {
      return !!this.$slots.actions
    },
    classes() {
      const classObj = {
        'alert--compact': this.appearance === 'compact',
        [`alert--${this.type}`]: this.type,
        [`alert--${this.position}`]: this.position,
      }
      return classObj
    },
    isWarningAlert() {
      return this.type === 'warning'
    },
    isErrorAlert() {
      return this.type === 'error'
    },
    isInfoAlert() {
      return this.type === 'info-neutral' || this.type === 'info-primary'
    },
    isSuccessAlert() {
      return this.type === 'success'
    },
    iconClass() {
      const classObj = {
        'iconoir-warning-triangle': this.isWarningAlert,
        'iconoir-info-circle': this.isInfoAlert,
        'iconoir-check-circle': this.isSuccessAlert,
        'iconoir-warning-circle': this.isErrorAlert,
      }
      return classObj
    },
    cssWidth() {
      if (this.width)
        return {
          '--alert-width': this.width + 'px',
        }
      return 'auto'
    },
  },
  methods: {
    close() {
      this.$emit('close')
    },
  },
}
</script>
