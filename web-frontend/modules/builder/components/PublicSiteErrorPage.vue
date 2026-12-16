<template>
  <div v-if="!redirecting" class="placeholder">
    <div class="placeholder__logo">
      <a
        v-if="!shouldCloseTab && homeRoute"
        :href="homeHref"
        @click.prevent="clearAndNavigate(homeRoute)"
      >
        <Logo class="placeholder__logo-image" />
      </a>
      <Logo v-else class="placeholder__logo-image" />
    </div>
    <h1 class="placeholder__title">{{ message }}</h1>
    <p v-if="error.statusCode === 404" class="placeholder__content">
      {{ $t('errorLayout.notFound') }}
    </p>
    <p v-else class="placeholder__content">{{ content }}</p>
    <div v-if="shouldCloseTab || homeRoute" class="placeholder__action">
      <Button
        v-if="shouldCloseTab"
        type="primary"
        icon="iconoir-xmark"
        size="large"
        @click="closeTab"
      >
        {{ $t('action.close') }}
      </Button>
      <Button
        v-else
        tag="a"
        :href="homeHref"
        type="primary"
        icon="iconoir-home"
        size="large"
        @click.prevent="onHome"
      >
        {{ $t('action.backToHome') }}
      </Button>
    </div>
  </div>
</template>

<script>
import { useHead } from '#app'
import { useI18n } from 'vue-i18n'

export default {
  props: {
    error: {
      type: Object,
      required: true,
    },
  },
  setup(props) {
    const { t } = useI18n()
    useHead(() => ({
      title: props.error.message || t('errorLayout.wrong'),
    }))
  },
  data() {
    return {
      redirecting: false,
    }
  },
  computed: {
    statusCode() {
      return (this.error && this.error.statusCode) || 500
    },
    message() {
      return this.error.message || this.$t('errorLayout.wrong')
    },
    content() {
      return this.error.content || this.$t('errorLayout.error')
    },
    shouldCloseTab() {
      return this.error.data?.closeTab === true
    },
    homeRoute() {
      if (
        this.$route.name === 'application-builder-page' ||
        this.$route.name === 'application-builder-preview'
      ) {
        return {
          name: this.$route.name,
          params: {
            builderId: this.$route.params.builderId,
            pathMatch: '',
          },
          query: null,
        }
      }
      // The URL matches no page of the application, like an unknown URL or the
      // health check. On the hostname of a published application, the home page
      // is still the root.
      if (this.$router.hasRoute('application-builder-page')) {
        return { name: 'application-builder-page', params: { pathMatch: '' } }
      }
      // In the preview, the application to go back to is part of the URL, so
      // there is no home page without a matching route.
      return null
    },
    homeHref() {
      return this.homeRoute
        ? this.$router.resolve(this.homeRoute).fullPath
        : null
    },
  },
  methods: {
    closeTab() {
      window.close()
    },
    clearAndNavigate(to) {
      window.location.replace(this.$router.resolve(to).fullPath)
    },
    onHome() {
      const homePath = this.$router.resolve(this.homeRoute).path
      if (this.$route.path === homePath) {
        this.$router.go(0)
      } else {
        this.clearAndNavigate(this.homeRoute)
      }
    },
  },
}
</script>
