<template>
  <div
    v-bind="getTriggerAttrs(open && showSearch)"
    role="group"
    class="dropdown"
    :class="{
      'dropdown--floating': !showInput,
      'dropdown--disabled': disabled,
      'dropdown--large': size === 'large',
      'dropdown--error': error,
    }"
    :tabindex="realTabindex"
    @focusin="focusin($event)"
    @focusout="focusout($event)"
  >
    <a v-if="showInput" class="dropdown__selected" @click="show()">
      <slot name="selectedValue">
        <template v-if="displayName !== null">
          <span class="dropdown__selected-text">{{ displayName }}</span>
        </template>
        <template v-else>{{
          notSelectedText === null ? $t('action.makeChoice') : notSelectedText
        }}</template>
      </slot>
      <i class="dropdown__toggle-icon iconoir-nav-arrow-down"></i>
    </a>
    <div
      ref="itemsContainer"
      class="dropdown__items"
      :class="{
        hidden: !open,
        'dropdown__items--fixed': fixedItemsImmutable,
      }"
    >
      <div v-if="showSearch" class="select__search">
        <i class="select__search-icon iconoir-search"></i>
        <input
          v-bind="open ? searchAttrs : undefined"
          ref="search"
          v-model="query"
          type="text"
          class="select__search-input"
          tabindex="0"
          :placeholder="searchText === null ? $t('action.search') : searchText"
          @input="search"
        />
      </div>
      <ul
        ref="items"
        v-auto-overflow-scroll
        class="select__items"
        :class="{ 'select__items--no-max-height': fixedItemsImmutable }"
        tabindex="-1"
        @scroll="scroll"
      >
        <DropdownItem
          v-if="addEmptyItem"
          :name="emptyItemDisplayName"
          :value="null"
        ></DropdownItem>
        <slot name="items" :results="results">
          <template v-if="resultItemComponent">
            <component
              :is="resultItemComponent"
              v-for="result in results"
              :key="result[idName]"
              :name="getResultName(result)"
              :value="result[idName]"
              :result="result"
            ></component>
          </template>
          <template v-else>
            <DropdownItem
              v-for="result in results"
              :key="result[idName]"
              :name="getResultName(result)"
              :value="result[idName]"
            ></DropdownItem>
          </template>
        </slot>
        <div v-if="loading" class="select__items-loading"></div>
      </ul>
      <slot name="footer" :hide="hide"></slot>
    </div>
  </div>
</template>

<script>
import {
  dropdownControlProps,
  useDropdownControl,
} from '@baserow/modules/core/composables/useDropdownControl'
import paginatedDropdown from '@baserow/modules/core/mixins/paginatedDropdown'

export default {
  name: 'PaginatedDropdown',
  mixins: [paginatedDropdown],
  props: {
    ...dropdownControlProps,
    fetchPage: {
      type: Function,
      required: true,
    },
    includeDisplayNameInSelectedEvent: {
      type: Boolean,
      required: false,
      default: false,
    },
    resultItemComponent: {
      type: [Object, Function],
      required: false,
      default: null,
    },
  },
  setup: useDropdownControl,
  methods: {
    getResultName(result) {
      return typeof this.valueName === 'function'
        ? this.valueName(result)
        : result[this.valueName]
    },
  },
}
</script>
