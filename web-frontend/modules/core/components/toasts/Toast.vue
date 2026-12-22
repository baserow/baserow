<template>
  <div
    class="toast"
    @focusin="pause"
    @focusout="scheduleClose"
    @mouseenter="pause"
    @mouseleave="scheduleClose"
  >
    <div v-if="type">
      <div class="toast__icon" :class="`toast__icon--${type}`">
        <i v-if="loading" class="toast__loading"></i>
        <i v-else-if="icon" :class="icon"></i>
      </div>
    </div>

    <div class="toast__content">
      <div v-if="hasTitleSlot" ref="title" class="toast__title">
        <slot name="title" />
      </div>
      <p v-if="hasContentSlot" ref="message" class="toast__message"><slot /></p>

      <div v-if="hasActionsSlot" class="toast__actions">
        <slot name="actions" />
      </div>
    </div>

    <button
      v-if="closeButton"
      type="button"
      :aria-label="$t('action.close')"
      class="toast__close"
      @click="$emit('close')"
    >
      <i class="iconoir-xmark"></i>
    </button>
  </div>
</template>

<script>
import announceNotification from '@baserow/modules/core/mixins/announceNotification'

export default {
  name: 'Toast',
  mixins: [announceNotification],
  props: {
    /**
     * The type of toast to display
     */
    type: {
      type: String,
      default: 'info-primary',
      validator: function (value) {
        return [
          'info-neutral',
          'info-primary',
          'warning',
          'error',
          'success',
        ].includes(value)
      },
    },
    /**
     * The icon to display in the toast.
     */
    icon: {
      type: String,
      default: null,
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
  },
  emits: ['close'],
  computed: {
    defaultAnnouncement() {
      return this.type === 'error' ? 'assertive' : 'polite'
    },
    hasTitleSlot() {
      return !!this.$slots.title
    },
    hasActionsSlot() {
      return !!this.$slots.actions
    },
    hasContentSlot() {
      return !!this.$slots.default
    },
  },
  mounted() {
    this.scheduleClose()
  },
  beforeUnmount() {
    this.pause()
  },
  methods: {
    pause() {
      clearTimeout(this.closeTimer)
    },
    scheduleClose() {
      this.pause()
      this.closeTimer = setTimeout(() => {
        if (!this.$el.matches(':focus-within, :hover')) {
          this.$emit('close')
        }
      }, 5000)
    },
  },
}
</script>
