<template>
  <div
    class="ab-dropdown"
    :class="{
      'ab-dropdown--floating': !showInput,
      'ab-dropdown--disabled': disabled,
    }"
    :tabindex="selectOnly ? undefined : realTabindex"
    @focusin="focusin($event)"
    @focusout="focusout($event)"
  >
    <a
      v-if="showInput"
      ref="trigger"
      class="ab-dropdown__selected"
      :tabindex="selectOnly ? realTabindex : undefined"
      :role="selectOnly ? 'combobox' : undefined"
      :aria-expanded="selectOnly ? open && hasItems : undefined"
      :aria-controls="selectOnly ? listboxId : undefined"
      :aria-activedescendant="activeOption?.optionId"
      :aria-labelledby="selectOnly ? labelId : undefined"
      :aria-label="selectOnly && !labelId ? accessibleLabel : undefined"
      :aria-required="selectOnly && required ? true : undefined"
      :aria-disabled="selectOnly && disabled ? true : undefined"
      :aria-invalid="selectOnly && errorId ? true : undefined"
      :aria-describedby="selectOnly ? errorId : undefined"
      @click="show()"
      @keydown="onSelectOnlyKeydown"
    >
      <template v-if="hasValue()">
        <slot name="value">
          <template v-if="multiple">
            <span class="ab-dropdown__selected-text">{{
              selectedName.join(', ')
            }}</span>
          </template>
          <template v-else>
            <i
              v-if="selectedIcon"
              class="ab-dropdown__selected-icon"
              :class="selectedIcon"
            />
            <img
              v-if="selectedImage"
              class="ab-dropdown__selected-image"
              :src="selectedImage"
            />
            <span class="ab-dropdown__selected-text">{{ selectedName }}</span>
          </template>
        </slot>
      </template>
      <template v-else>
        <slot name="defaultValue">
          <span class="ab-dropdown__selected-placeholder">{{
            placeholder ? placeholder : $t('action.makeChoice')
          }}</span>
        </slot>
      </template>
      <i class="ab-dropdown__toggle-icon iconoir-nav-arrow-down"></i>
    </a>
    <div
      ref="itemsContainer"
      class="ab-dropdown__items"
      :class="{
        hidden: !open,
        'ab-dropdown__items--fixed': fixedItemsImmutable,
        'ab-dropdown__items--max-width': maxWidth,
      }"
      @mousedown.left.self="selectOnly && $event.preventDefault()"
    >
      <div v-if="showSearch" class="select__search">
        <i class="select__search-icon iconoir-search"></i>
        <input
          ref="search"
          v-model="query"
          type="text"
          class="select__search-input"
          :placeholder="searchText === null ? $t('action.search') : searchText"
          tabindex="0"
          @keyup="emitSearch ? $emit('query-change', query) : search(query)"
        />
      </div>
      <ul
        v-show="hasItems"
        :id="selectOnly ? listboxId : undefined"
        ref="items"
        v-auto-overflow-scroll
        class="select__items"
        :class="{ 'select__items--no-max-height': fixedItemsImmutable }"
        :role="selectOnly ? 'listbox' : undefined"
        :aria-labelledby="selectOnly ? labelId : undefined"
        :aria-label="selectOnly && !labelId ? accessibleLabel : undefined"
        tabindex="-1"
        @focus="keepTriggerFocus"
        @scroll="$emit('scroll', $event)"
      >
        <slot></slot>
      </ul>
      <div
        v-if="!hasItems"
        class="select__items--empty"
        :role="selectOnly ? 'status' : undefined"
        @mousedown.left="selectOnly && $event.preventDefault()"
      >
        <slot name="emptyState">
          {{ $t('dropdown.empty') }}
        </slot>
      </div>
      <div v-if="showFooter" class="select__footer">
        <slot name="footer"></slot>
      </div>
    </div>
  </div>
</template>

<script>
import { useId } from 'vue'

import dropdown from '@baserow/modules/core/mixins/dropdown'

const TYPEAHEAD_TIMEOUT_MS = 500

export default {
  name: 'ABDropdown',
  mixins: [dropdown],
  props: {
    /**
     * When `emitSearch` is set to `true`, this will emit the search
     * query instead of performing local, per dropdown-item, search.
     */
    emitSearch: {
      type: Boolean,
      default: false,
    },
    selectOnly: {
      type: Boolean,
      default: false,
    },
    labelId: {
      type: String,
      default: null,
    },
    accessibleLabel: {
      type: String,
      default: '',
    },
    required: {
      type: Boolean,
      default: false,
    },
    errorId: {
      type: String,
      default: null,
    },
  },
  emits: ['query-change', 'scroll'],
  setup() {
    return { listboxId: `ab-dropdown-listbox-${useId()}` }
  },
  data() {
    return {
      optionFocus: null,
      typeaheadQuery: '',
      lastTypeaheadTime: 0,
    }
  },
  computed: {
    handleKeyboardOnBody() {
      return !this.selectOnly
    },
    selectedOption() {
      return this.visibleDropdownItems.find((item) => item.isActive(item.value))
    },
    focusedOption() {
      const id = this.optionFocus?.optionId
      return id
        ? this.selectableDropdownItems.find((item) => item.optionId === id)
        : undefined
    },
    activeOption() {
      return this.selectOnly && this.open
        ? (this.focusedOption ?? this.selectedOption)
        : undefined
    },
    keyboardOption() {
      return this.optionFocus?.fromKeyboard ? this.focusedOption : undefined
    },
  },
  watch: {
    open(isOpen) {
      if (!isOpen) {
        this.optionFocus = null
        this.typeaheadQuery = ''
      }
    },
  },
  methods: {
    keepTriggerFocus() {
      if (this.selectOnly) {
        this.$refs.trigger?.focus({ preventScroll: true })
      }
    },
    onSelectOnlyKeydown(event) {
      if (!this.selectOnly || this.disabled || event.defaultPrevented) {
        return
      }
      if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) {
        return
      }

      const { key } = event
      if (key === 'Tab' && this.open) {
        this.commitKeyboardOption(this.keyboardOption)
        return
      }

      const previousQuery =
        this.open &&
        event.timeStamp - this.lastTypeaheadTime < TYPEAHEAD_TIMEOUT_MS
          ? this.typeaheadQuery
          : ''
      const activates = key === 'Enter' || (key === ' ' && !previousQuery)
      const moves = key === 'ArrowDown' || key === 'ArrowUp'
      const types = Array.from(key).length === 1
      const cancels = key === 'Escape' && this.open
      if (!activates && !moves && !types && !cancels) {
        return
      }

      event.preventDefault()
      event.stopPropagation()

      if (cancels) {
        this.hide()
      } else if (!this.open && activates) {
        this.show()
      } else if (activates) {
        if (this.optionFocus?.fromKeyboard) {
          this.commitKeyboardOption(this.keyboardOption)
        } else if (this.activeOption && !this.activeOption.disabled) {
          this.commitKeyboardOption(this.activeOption)
        }
      } else {
        this.show()
        if (moves) {
          const next = this.getAdjacentDropdownItem(
            this.activeOption,
            key === 'ArrowUp'
          )
          this.focusOption(next, true)
        } else {
          this.matchTypeahead(event, previousQuery)
        }
      }
    },
    commitKeyboardOption(option) {
      if (option && !option.isActive(option.value)) {
        this.select(option.value)
      } else {
        this.hide()
      }
    },
    matchTypeahead(event, previousQuery) {
      const letter = event.key.toLowerCase().normalize()
      const repeats = previousQuery === letter
      const query = repeats ? letter : previousQuery + letter
      this.typeaheadQuery = query
      this.lastTypeaheadTime = event.timeStamp

      const items = this.selectableDropdownItems
      const start = repeats ? items.indexOf(this.activeOption) + 1 : 0
      const orderedItems = [...items.slice(start), ...items.slice(0, start)]
      const match = orderedItems.find((item) =>
        item.displayedLabel().toLowerCase().normalize().startsWith(query)
      )
      this.focusOption(match, true)
    },
    focusOption(item, fromKeyboard = false) {
      if (!item || item.disabled) {
        return
      }
      const { optionId } = item
      if (
        this.optionFocus?.optionId !== optionId ||
        this.optionFocus.fromKeyboard !== fromKeyboard
      ) {
        this.optionFocus = { optionId, fromKeyboard }
      }
      if (fromKeyboard) {
        this.$nextTick(() => {
          if (this.open && this.keyboardOption === item) {
            this.scrollToDropdownItem(item)
          }
        })
      }
    },
  },
}
</script>
