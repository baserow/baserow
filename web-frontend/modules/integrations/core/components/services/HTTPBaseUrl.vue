<template>
  <span class="http-base-url" :title="baseUrl">{{ shownUrl }}</span>
</template>

<script setup>
/**
 * The base URL of an HTTP authentication, shown before a request's URL, which
 * is joined to it. The scheme is left out to keep it short.
 */
import { computed } from 'vue'

const props = defineProps({
  baseUrl: {
    type: String,
    required: true,
  },
})

const shownUrl = computed(() => props.baseUrl.replace(/^https?:\/\//i, ''))
</script>
