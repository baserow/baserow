<template>
  <div ref="root" class="live-region">
    <div role="status" aria-atomic="true">{{ messages.status }}</div>
    <div role="alert" aria-atomic="true">{{ messages.alert }}</div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useNuxtApp } from '#app'

const { $announcer } = useNuxtApp()
const root = ref(null)
const messages = reactive({ status: '', alert: '' })
let unregister
onMounted(() => {
  unregister = $announcer.register(messages, root.value.closest('.modal__box'))
})
onBeforeUnmount(() => unregister?.())
</script>
