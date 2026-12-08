<template>
  <li
    :id="parent.selectOnly ? optionId : undefined"
    :role="parent.selectOnly ? 'option' : undefined"
    :aria-selected="parent.selectOnly ? selected : undefined"
    :aria-disabled="parent.selectOnly && disabled ? true : undefined"
    class="ab-dropdownitem__item ab-dropdownitem__item--no-options"
    :class="{
      'ab-dropdownitem__item--single': !multiple.value,
      hidden: !isVisible(query),
      active: selected,
      disabled: disabled,
      hover: parent.selectOnly
        ? parent.activeOption?.optionId === optionId
        : isHovering(value),
    }"
    @click="
      parent.selectOnly ? select(value, disabled) : $emit('click', $event)
    "
    @mousedown.left="parent.selectOnly && $event.preventDefault()"
  >
    <component
      :is="parent.selectOnly ? 'div' : 'a'"
      class="ab-dropdownitem__item-link"
      @click="!parent.selectOnly && select(value, disabled)"
      @mousemove="onMouseMove"
    >
      <div ref="label" class="ab-dropdownitem__item-name">
        <div v-if="multiple.value" class="ab-dropdownitem__item-name-checkbox">
          <Checkbox :disabled="disabled" :checked="isActive(value)"></Checkbox>
        </div>
        <slot>
          <span class="ab-dropdownitem__item-name-text" :title="name">{{
            name
          }}</span>
        </slot>
      </div>
      <div
        v-if="description !== null"
        class="ab-dropdownitem__item-description"
      >
        {{ description }}
      </div>
    </component>
    <i
      v-if="!multiple.value"
      class="ab-dropdownitem__item-active-icon iconoir-check"
    ></i>
  </li>
</template>

<script>
import { useId } from 'vue'

import dropdownItem from '@baserow/modules/core/mixins/dropdownItem'

export default {
  name: 'ABDropdownItem',
  mixins: [dropdownItem],
  emits: ['click'],
  setup() {
    return { optionId: `ab-dropdown-option-${useId()}` }
  },
  computed: {
    selected() {
      return this.parent.selectOnly
        ? this.parent.selectedOption?.optionId === this.optionId
        : this.isActive(this.value)
    },
  },
  methods: {
    onMouseMove() {
      if (this.parent.selectOnly) {
        this.parent.focusOption(this)
      } else {
        this.hover(this.value, this.disabled)
      }
    },
    displayedLabel() {
      return this.$refs.label.textContent.trim()
    },
  },
}
</script>
