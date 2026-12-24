<template>
  <!-- Always rendered: the popup keeps the element mounted before items load. -->
  <div>
    <ul
      v-if="items.length"
      :id="id"
      role="listbox"
      class="docs-slash-menu"
      :aria-label="heading ?? $t('docsSlashMenu.label')"
      tabindex="0"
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
        @mousemove="onMouseMove($event, index)"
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
import { nextTick, onBeforeUnmount, ref, watch, watchEffect } from 'vue'

import { uuid } from '@baserow/modules/core/utils/string'

const props = defineProps({
  items: { type: Array, required: true },
  command: { type: Function, required: true },
  editor: { type: Object, required: true },
  // Shown above the items, and names the list.
  heading: { type: String, default: null },
})

// Not `useId`: it starts over in every popup, so ids would repeat on the page.
const id = `docs-menu-${uuid()}`
const selectedIndex = ref(0)
const itemElements = ref([])

watch(
  () => props.items,
  () => (selectedIndex.value = 0)
)

// The focus stays in the editor, so it tells screen readers which item is
// selected.
function describeMenu(attributes) {
  const element = props.editor.view.dom
  for (const [name, value] of Object.entries(attributes)) {
    if (value === null) element.removeAttribute(name)
    else element.setAttribute(name, value)
  }
}
watchEffect(
  () =>
    describeMenu({
      'aria-controls': props.items.length ? id : null,
      'aria-activedescendant': props.items.length
        ? `${id}-${selectedIndex.value}`
        : null,
    }),
  { flush: 'post' }
)
onBeforeUnmount(() => {
  // Another menu may have opened since and describe itself.
  if (props.editor.view.dom.getAttribute('aria-controls') === id) {
    describeMenu({ 'aria-controls': null, 'aria-activedescendant': null })
  }
})

// The list scrolling under a resting mouse isn't the mouse choosing an item.
let mousePosition = null
function onMouseMove({ screenX, screenY }, index) {
  const position = `${screenX},${screenY}`
  if (position === mousePosition) return
  mousePosition = position
  selectedIndex.value = index
}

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
