<template>
  <!-- must be in sync with `modules/core/components/Logo.vue` apart from the label. -->
  <div class="logo">
    <div v-if="showLabel()" class="logo__label">by Baserow</div>
    <img
      :src="getLogoUrl()"
      v-bind="$attrs"
      :class="[{ 'logo__image--light': !hasCoBrandingLogo() }, $attrs.class]"
    />
    <img
      v-if="!hasCoBrandingLogo()"
      :src="baserowLogoWhite"
      v-bind="$attrs"
      :class="['logo__image--dark', $attrs.class]"
    />
  </div>
</template>

<script>
import baserowLogo from '@baserow/modules/core/static/img/logo.svg?url'
import baserowLogoWhite from '@baserow/modules/core/static/img/logo-white.svg?url'

export default {
  name: 'EnterpriseLogo',
  data() {
    return { baserowLogoWhite }
  },
  methods: {
    hasCoBrandingLogo() {
      return !!this.$store.getters['settings/get'].co_branding_logo
    },
    showLabel() {
      const settings = this.$store.getters['settings/get']
      return !!settings.co_branding_logo
    },
    getLogoUrl(parent) {
      const settings = this.$store.getters['settings/get']
      if (settings.co_branding_logo) {
        return settings.co_branding_logo.url
      }
      return baserowLogo
    },
  },
}
</script>
