<template>
  <div class="form-view__submitted">
    <template v-if="isRedirect">
      <h1 ref="message" tabindex="-1" class="form-view__submitted-message">
        {{ defaultActionMessage }}
      </h1>
      <div class="form-view__redirecting-description">
        You're being redirected to {{ submitActionRedirectUrl }}.
      </div>
      <div class="form-view__redirecting-loading">
        <div class="loading-absolute-center"></div>
      </div>
    </template>
    <!-- prettier-ignore -->
    <h1 v-else ref="message" tabindex="-1" class="form-view__submitted-message whitespace-pre-wrap">{{ submitActionMessageOrDefault }}</h1>
    <FormViewFooterLinks
      :show-logo="showLogo"
      show-report-abuse
      :identifier="$route.params.slug"
    ></FormViewFooterLinks>
  </div>
</template>

<script>
import FormViewFooterLinks from '@baserow/modules/database/components/view/form/FormViewFooterLinks'

export default {
  name: 'FormViewSubmitted',
  components: {
    FormViewFooterLinks,
  },
  props: {
    isRedirect: {
      type: Boolean,
      required: true,
    },
    submitActionRedirectUrl: {
      type: String,
      required: true,
    },
    submitActionMessage: {
      type: String,
      required: true,
    },
    showLogo: {
      type: Boolean,
      required: true,
    },
  },
  computed: {
    defaultActionMessage() {
      return 'Thanks for submitting the form!'
    },
    submitActionMessageOrDefault() {
      return this.submitActionMessage || this.defaultActionMessage
    },
  },
  mounted() {
    this.$refs.message.focus()
  },
}
</script>
