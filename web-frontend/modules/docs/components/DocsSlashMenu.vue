<template>
  <!-- Always rendered: the popup keeps the element mounted before items load. -->
  <div>
    <ul v-if="items.length" class="docs-slash-menu">
      <li
        v-for="(item, index) in items"
        :key="item.name"
        ref="item"
        class="docs-slash-menu__item"
        :class="{ 'docs-slash-menu__item--selected': index === selectedIndex }"
        @mouseenter="selectedIndex = index"
        @mousedown.prevent
        @click="command(item)"
      >
        <i class="docs-slash-menu__icon" :class="item.icon"></i>
        {{ item.name }}
      </li>
    </ul>
  </div>
</template>

<script>
export default {
  name: 'DocsSlashMenu',
  props: {
    items: { type: Array, required: true },
    command: { type: Function, required: true },
  },
  data() {
    return { selectedIndex: 0 }
  },
  watch: {
    items() {
      this.selectedIndex = 0
    },
  },
  methods: {
    onKeyDown({ event }) {
      const count = this.items.length
      if (!count) {
        return false
      }
      if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        const step = event.key === 'ArrowUp' ? -1 : 1
        this.selectedIndex = (this.selectedIndex + step + count) % count
        this.$nextTick(() =>
          this.$refs.item[this.selectedIndex]?.scrollIntoView({
            block: 'nearest',
          })
        )
        return true
      }
      if (event.key === 'Enter' || event.key === 'Tab') {
        this.command(this.items[this.selectedIndex])
        return true
      }
      return false
    },
  },
}
</script>
