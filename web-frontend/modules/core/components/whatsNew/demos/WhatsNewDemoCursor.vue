<template>
  <svg
    class="whats-new-demo__cursor"
    :class="{ 'whats-new-demo__cursor--click': clicking }"
    :style="{ left: `${x}%`, top: `${y}%` }"
    viewBox="0 0 16 20"
    aria-hidden="true"
  >
    <path d="M1 1v15l4-4 3 7 3-1-3-7h6z" />
  </svg>
</template>

<script setup>
defineProps({
  /** Horizontal position in percent of the demo. */
  x: { type: Number, required: true },
  /** Vertical position in percent of the demo. */
  y: { type: Number, required: true },
  clicking: { type: Boolean, default: false },
})
</script>
