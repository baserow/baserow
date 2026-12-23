<template>
  <div class="assistant-onboarding">
    <div class="assistant-onboarding__logo">
      <img :src="image" alt="kuma" width="56" height="56" />
    </div>
    <div class="assistant-onboarding__title">
      <i class="iconoir-magic-wand assistant-onboarding__title-icon"></i>
      Kuma is building your database
    </div>
    <div class="assistant-onboarding__message">
      <div class="assistant-onboarding__loading-wrapper">
        <div class="assistant-onboarding__loading"></div>
      </div>
      <div class="assistant-onboarding__text">
        {{ message }}
      </div>
    </div>
  </div>
</template>

<script>
import { mapGetters } from 'vuex'
import image from '@baserow_enterprise/assets/images/kuma.svg?url'

export default {
  name: 'AssistantOnboardingMessage',
  data() {
    return { lastReasoning: null }
  },
  computed: {
    ...mapGetters({
      messages: 'assistant/messages',
    }),
    message() {
      return (
        this.lastReasoning ?? this.$t('assistantOnboardingMessage.instructing')
      )
    },
    reasoning() {
      const messages = Array.isArray(this.messages) ? this.messages : []
      return [...messages]
        .reverse()
        .find(
          (m) =>
            m?.role === 'ai' &&
            m?.reasoning === true &&
            typeof m?.content === 'string' &&
            m.content.trim()
        )?.content
    },
    image() {
      return image
    },
  },
  watch: {
    reasoning: {
      // The final answer replaces the reasoning in the messages.
      handler(reasoning) {
        this.lastReasoning = reasoning ?? this.lastReasoning
      },
      immediate: true,
    },
  },
}
</script>
