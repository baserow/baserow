<template>
  <div ref="root" class="live-region">
    <div role="status" aria-atomic="true">{{ messages.status }}</div>
    <div role="alert" aria-atomic="true">{{ messages.alert }}</div>
  </div>
</template>

<script setup>
import { inject, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useNuxtApp } from '#app'

const { $announcer } = useNuxtApp()
const scope = inject('announcementScope', null)
const root = ref(null)
const messages = reactive({ status: '', alert: '' })
let unregister
onMounted(() => {
  // Dialogs place the region directly in the container that should own toasts.
  const dialog = scope ? root.value.parentElement : null
  unregister = $announcer.register(messages, dialog, scope)
})
onBeforeUnmount(() => unregister?.())
</script>
