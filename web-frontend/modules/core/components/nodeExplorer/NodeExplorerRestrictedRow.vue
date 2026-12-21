<template>
  <div
    class="node-explorer-content node-explorer-content--restricted"
    aria-disabled="true"
  >
    <i class="iconoir-lock" aria-hidden="true" />
    <span class="node-explorer-content__name">{{ item.name }}</span>
    <i
      v-tooltip:[tooltipOptions]="item.explanation"
      class="iconoir-info-circle node-explorer-content__info"
      tooltip-position="top"
      tabindex="0"
      role="img"
      :aria-label="item.name + ' — ' + item.explanation"
    />
  </div>
</template>

<script setup>
defineProps({ item: { type: Object, required: true } })
const tooltipOptions = {
  showOnFocus: true,
  contentClasses: [
    'tooltip__content--expandable',
    'node-explorer-content__tooltip',
  ],
}
</script>
