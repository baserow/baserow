<template>
  <!-- Always rendered: the popup keeps the element mounted before items load. -->
  <div>
    <ul
      v-if="items.length"
      role="listbox"
      class="docs-slash-menu"
      :aria-label="heading ?? $t('docsSlashMenu.label')"
      tabindex="-1"
      @mousedown.prevent
    >
      <li v-if="heading" class="docs-slash-menu__heading" role="presentation">
        {{ heading }}
      </li>
      <li
        v-for="(item, index) in items"
        :id="`${id}-${index}`"
        :key="item.id ?? item.name"
        ref="itemElements"
        role="option"
        :aria-selected="index === selectedIndex"
        class="docs-slash-menu__item"
        :class="{ 'docs-slash-menu__item--selected': index === selectedIndex }"
        @mouseenter="selectedIndex = index"
        @mousedown.prevent
        @click="command(item)"
      >
        <i
          class="docs-slash-menu__icon"
          :class="item.icon"
          aria-hidden="true"
        ></i>
        {{ item.name }}
      </li>
    </ul>
  </div>
</template>

<script setup>
import { nextTick, ref, useId, watch } from 'vue'

const props = defineProps({
  items: { type: Array, required: true },
  command: { type: Function, required: true },
  // Shown above the items, and names the list.
  heading: { type: String, default: null },
})

const id = useId()
const selectedIndex = ref(0)
const itemElements = ref([])

watch(
  () => props.items,
  () => (selectedIndex.value = 0)
)

// Like the mention list, the arrow keys stop at the first and last item.
function onKeyDown({ event }) {
  const count = props.items.length
  if (!count) {
    return false
  }
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    const step = event.key === 'ArrowUp' ? -1 : 1
    selectedIndex.value = Math.min(
      count - 1,
      Math.max(0, selectedIndex.value + step)
    )
    nextTick(() =>
      itemElements.value[selectedIndex.value]?.scrollIntoView({
        block: 'nearest',
      })
    )
    return true
  }
  if (event.key === 'Enter' || event.key === 'Tab') {
    props.command(props.items[selectedIndex.value])
    return true
  }
  return false
}

defineExpose({ onKeyDown })
</script>
