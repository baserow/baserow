<template>
  <div v-if="title" class="dropdown-section">
    <div class="dropdown-section__title">{{ title }}</div>
    <slot></slot>
  </div>
  <slot v-else></slot>
</template>

<script>
export default {
  name: 'DropdownSection',
  props: {
    /**
     * Without a title the items are listed as they are, for a list that only
     * sometimes needs its sections.
     */
    title: {
      type: String,
      required: false,
      default: null,
    },
  },
}
</script>
