<template>
  <div class="whats-new-stage" aria-hidden="true">
    <div v-if="feature.demo" ref="fit" class="whats-new-stage__fit">
      <div
        class="whats-new-stage__scaled"
        :style="{ transform: `translate(-50%, -50%) scale(${scale})` }"
      >
        <component :is="feature.demo" :time="time" />
      </div>
    </div>
    <div v-else class="whats-new-stage__icon">
      <i :class="products[feature.product].icon"></i>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { WHATS_NEW_PRODUCTS as products } from '@baserow/modules/core/whatsNew'

// The demos are laid out for this size and scaled to fit the stage.
const WIDTH = 560
const HEIGHT = 380
// The demos have played out by then, so the clock stops.
const LAST_FRAME = 10000

defineProps({
  /** A feature of `WHATS_NEW_RELEASES`. Key the component by its id. */
  feature: { type: Object, required: true },
})

const fit = ref(null)
const scale = ref(1)
// Until the browser takes over, and with reduced motion, the last frame shows.
const time = ref(Infinity)

let frame = null
let start = null
function tick(now) {
  start ??= now
  time.value = now - start
  frame = time.value < LAST_FRAME ? requestAnimationFrame(tick) : null
}

let observer = null
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect
    scale.value = Math.min(width / WIDTH, height / HEIGHT, 1)
  })
  if (fit.value) observer.observe(fit.value)
  if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    time.value = 0
    frame = requestAnimationFrame(tick)
  }
})
onBeforeUnmount(() => {
  cancelAnimationFrame(frame)
  observer.disconnect()
})
</script>
