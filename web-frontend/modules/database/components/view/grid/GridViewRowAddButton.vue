<template>
  <!-- Only the fixed section is a tab stop. The scrolling section extends
       the same click target across the remaining columns. -->
  <button
    v-if="includeRowDetails"
    type="button"
    class="grid-view__add-row"
    :aria-label="label || $t('gridView.addRow')"
    @keydown.enter.space.tab.stop
  >
    <i class="grid-view__add-row-icon iconoir-plus"></i>
  </button>
  <div v-else class="grid-view__add-row" aria-hidden="true"></div>
</template>

<script setup>
defineProps({
  includeRowDetails: { type: Boolean, required: true },
  label: { type: String, default: '' },
})
</script>
