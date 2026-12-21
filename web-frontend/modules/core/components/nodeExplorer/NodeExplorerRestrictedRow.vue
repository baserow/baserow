<template>
  <div class="node-explorer-content node-explorer-content--restricted">
    <span
      v-tooltip:[tooltipOptions]="item.explanation"
      class="node-explorer-content__restriction"
      tabindex="0"
      role="button"
      aria-disabled="true"
      :aria-label="item.name + ' — ' + item.explanation"
    >
      <i class="iconoir-lock" aria-hidden="true" />
      <span class="node-explorer-content__name">{{ item.name }}</span>
      <span class="node-explorer-content__reason">{{ item.tag }}</span>
    </span>
    <ButtonText
      v-if="item.action"
      size="small"
      button-type="button"
      :aria-label="item.action.label + ' — ' + item.name"
      @click.stop="$emit('action', item.action)"
    >
      {{ item.action.label }}
    </ButtonText>
  </div>
</template>

<script setup>
defineProps({ item: { type: Object, required: true } })
defineEmits(['action'])
const tooltipOptions = { showOnFocus: true }
</script>
