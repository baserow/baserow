<template>
  <div class="assistant__input">
    <div class="assistant__input-status" :class="{ 'is-running': isRunning }">
      <i class="iconoir-sparks assistant__input-status-icon"></i>
      <span v-if="!isRunning" class="assistant__status-message">
        {{ $t('assistantInputMessage.statusWaiting') }}
      </span>
      <span v-else class="assistant__status-message">
        {{ runningMessage || $t('assistant.statusThinking') }}
      </span>
    </div>
    <div class="assistant__input-section" :class="{ 'is-running': isRunning }">
      <div class="assistant__input-wrapper has-context">
        <AssistantUiContext :ui-context="uiContext" :label="contextLabel" />

        <textarea
          ref="textarea"
          :value="modelValue"
          class="assistant__input-textarea"
          :placeholder="$t('assistantInputMessage.placeholder')"
          :rows="minRows"
          :maxlength="maxlength"
          @input="$emit('update:modelValue', $event.target.value)"
          @keydown.enter="handleEnter"
        ></textarea>

        <button
          type="button"
          class="assistant__send-button"
          :class="{
            'assistant__send-button--disabled': sendDisabled,
            'assistant__send-button--is-running': isRunning,
            'assistant__send-button--is-cancelling': isCancelling,
          }"
          :disabled="sendDisabled"
          :title="
            isRunning && !disabled
              ? $t('assistantInputMessage.stop')
              : $t('assistantInputMessage.send')
          "
          @click="handleButtonClick"
        >
          <i v-if="!isRunning" class="iconoir-arrow-up"></i>
          <i v-else-if="disabled" class="loading"></i>
          <i v-else class="iconoir-square assistant__send-button-icon-stop"></i>
        </button>
      </div>
    </div>
  </div>
</template>

<script>
import AssistantUiContext from '@baserow_enterprise/components/assistant/AssistantUiContext'

export default {
  name: 'AssistantInputMessage',
  emits: ['cancel-message', 'send-message', 'update:modelValue'],
  components: {
    AssistantUiContext,
  },
  props: {
    modelValue: { type: String, default: '' },
    maxlength: { type: Number, default: undefined },
    contextLabel: { type: String, default: '' },
    disabled: Boolean,
    uiContext: {
      type: Object,
      default: () => ({}),
    },
    isRunning: {
      type: Boolean,
      default: false,
    },
    isCancelling: {
      type: Boolean,
      default: false,
    },
    runningMessage: {
      type: String,
      default: '',
    },
  },
  data() {
    return {
      minRows: 1,
      maxRows: 6,
    }
  },
  computed: {
    sendDisabled() {
      return (
        this.disabled ||
        (!this.modelValue.trim() && !this.isRunning) ||
        this.isCancelling
      )
    },
  },
  watch: {
    modelValue() {
      this.$nextTick(this.adjustHeight)
    },
  },
  mounted() {
    this.calculateLineHeight()
    this.adjustHeight()
  },
  methods: {
    setCurrentMessage(message) {
      this.$emit('update:modelValue', message)

      this.$nextTick(() => {
        this.calculateLineHeight()
        this.adjustHeight()
        this.focus()
      })
    },
    focus() {
      this.$refs.textarea.focus()
    },
    handleEnter(event) {
      // If shift key is pressed, allow the default behavior (new line)
      if (!event.shiftKey && !event.isComposing && event.keyCode !== 229) {
        event.preventDefault()
        if (!this.isRunning) {
          this.sendMessage()
        }
      }
    },
    handleButtonClick() {
      if (this.isRunning) {
        this.cancelMessage()
      } else {
        this.sendMessage()
      }
    },
    sendMessage() {
      const message = this.modelValue.trim()
      if (!message || this.isRunning || this.disabled) return

      this.$emit('send-message', message)
    },
    cancelMessage() {
      if (!this.isRunning || this.isCancelling) return
      this.$emit('cancel-message')
    },
    calculateLineHeight() {
      const textarea = this.$refs.textarea
      const computedStyle = window.getComputedStyle(textarea)
      this.lineHeight = parseInt(computedStyle.lineHeight) || 24
    },
    adjustHeight() {
      const textarea = this.$refs.textarea
      if (!textarea) return

      // Reset height to auto to get the correct scrollHeight
      textarea.style.height = 'auto'

      // Calculate the number of lines
      const scrollHeight = textarea.scrollHeight
      const minHeight = this.lineHeight * this.minRows
      const maxHeight = this.lineHeight * this.maxRows

      // Set the height based on content, within min/max bounds
      const newHeight = Math.max(minHeight, Math.min(scrollHeight, maxHeight))

      textarea.style.height = newHeight + 'px'
      textarea.style.overflowY = scrollHeight > maxHeight ? 'auto' : 'hidden'
    },
  },
}
</script>
