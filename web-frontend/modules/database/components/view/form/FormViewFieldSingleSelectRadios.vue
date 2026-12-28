<template>
  <RowFieldControl group :label="field.name" :error="visibleError">
    <div v-if="field.select_options.length === 0" class="control--messages">
      <p>{{ $t('formViewField.noSelectOptions') }}</p>
    </div>
    <RadioGroup
      :model-value="valueId"
      :options="options"
      vertical-layout
      @input=";[touch(), updateValue($event, value)]"
    >
    </RadioGroup>

    <div v-if="!required" class="margin-top-1">
      <a @click=";[touch(), updateValue(null, value)]">clear value</a>
    </div>
  </RowFieldControl>
</template>

<script>
import RowFieldControl from '@baserow/modules/database/components/row/RowFieldControl'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import singleSelectField from '@baserow/modules/database/mixins/singleSelectField'

export default {
  name: 'FormViewSingleSelectRadios',
  components: { RowFieldControl },
  mixins: [rowEditField, singleSelectField],

  computed: {
    options() {
      return this.field.select_options.map((option) => ({
        label: option.value,
        value: option.id,
      }))
    },
  },
}
</script>
