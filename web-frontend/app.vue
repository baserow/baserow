<template>
  <LiveRegion />
  <NuxtLoadingIndicator :throttle="500" :hide-delay="0" />
  <NuxtLayout>
    <NuxtPage />
  </NuxtLayout>
</template>

<script setup>
import LiveRegion from '@baserow/modules/core/components/LiveRegion'
</script>
