<template>
  <TemplatePage />
</template>

<script setup>
import TemplatePage from '@baserow/modules/core/components/template/TemplatePage'

// Keeps the page mounted when another template is opened from its list, so that
// the list keeps its search and category.
definePageMeta({
  key: 'template',
  middleware: [
    'settings',
    (to) => {
      const { $store } = useNuxtApp()
      if (
        $store.getters['auth/isAuthenticated'] &&
        $store.getters['auth/getUserObject'].completed_onboarding
      ) {
        return navigateTo(
          { name: 'all-workspaces', query: { template: to.params.slug } },
          { replace: true }
        )
      }
    },
  ],
})
</script>
