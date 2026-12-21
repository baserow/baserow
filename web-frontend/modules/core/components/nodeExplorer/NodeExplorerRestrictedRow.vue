<template>
  <div
    v-tooltip:[tooltipOptions]="item.explanation"
    class="node-explorer-content node-explorer-content--restricted"
    tabindex="0"
    role="button"
    aria-disabled="true"
    :aria-label="item.name + ' — ' + item.explanation"
  >
    <i class="iconoir-lock" aria-hidden="true" />
    <span class="node-explorer-content__name">{{ item.name }}</span>
    <span class="node-explorer-content__reason">{{ item.tag }}</span>
  </div>
</template>

<script setup>
defineProps({ item: { type: Object, required: true } })
const tooltipOptions = { showOnFocus: true }
</script>
