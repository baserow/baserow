<template>
  <RowFieldControl
    v-slot="{ controlAttrs, invalid }"
    :label="field.name"
    :error="visibleError"
  >
    <FieldSelectOptionsDropdown
      v-bind="controlAttrs"
      :value="valueId"
      :options="singleSelectOptions"
      :allow-create-option="allowCreateOptions"
      :disabled="readOnly"
      :error="invalid"
      :fixed-items="true"
      size="large"
      @input="updateValue($event, value)"
      @create-option="createOption($event)"
      @hide="touch()"
    ></FieldSelectOptionsDropdown>
  </RowFieldControl>
</template>

<script>
import RowFieldControl from '@baserow/modules/database/components/row/RowFieldControl'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import singleSelectField from '@baserow/modules/database/mixins/singleSelectField'
import FieldSelectOptionsDropdown from '@baserow/modules/database/components/field/FieldSelectOptionsDropdown'

export default {
  name: 'RowEditFieldSingleSelect',
  components: { RowFieldControl, FieldSelectOptionsDropdown },
  mixins: [rowEditField, singleSelectField],
  props: {
    allowCreateOptions: {
      type: Boolean,
      default: true,
      required: false,
    },
  },
  computed: {
    singleSelectOptions() {
      if (this.field.select_options) {
        return this.field.select_options
      } else if (this.value) {
        return [this.value]
      } else {
        return []
      }
    },
  },
}
</script>
