<template>
  <RowFieldControl
    v-slot="{ controlAttrs, invalid }"
    :label="field.name"
    :error="visibleError"
  >
    <PaginatedDropdown
      v-bind="controlAttrs"
      :fetch-page="fetchPage"
      :value="dropdownValue"
      :add-empty-item="!required"
      :initial-display-name="initialDisplayName"
      :error="invalid"
      :fetch-on-open="lazyLoad"
      :disabled="readOnly"
      :include-display-name-in-selected-event="true"
      :value-name="rowDisplayName"
      @input="updateValue($event)"
      @hide="touch()"
    ></PaginatedDropdown>
  </RowFieldControl>
</template>

<script>
import RowFieldControl from '@baserow/modules/database/components/row/RowFieldControl'
import PaginatedDropdown from '@baserow/modules/core/components/PaginatedDropdown'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import formViewLinkRowField from '@baserow/modules/database/mixins/formViewLinkRowField'

export default {
  name: 'FormViewFieldLinkRow',
  components: { RowFieldControl, PaginatedDropdown },
  mixins: [rowEditField, formViewLinkRowField],
  emits: ['update'],
  computed: {
    dropdownValue() {
      return this.value.length === 0 ? false : this.value[0].id
    },
    initialDisplayName() {
      return this.value.length === 0 ? '' : this.rowDisplayName(this.value[0])
    },
  },
  methods: {
    updateValue({ value, displayName, item }) {
      if (value === null || value === '') {
        this.$emit('update', [], this.value)
        return
      }
      const selection = [
        { id: value, value: this.resolveRowValue(item, displayName) },
      ]
      this.$emit('update', selection, this.value)
    },
  },
}
</script>
