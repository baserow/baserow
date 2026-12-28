<template>
  <div class="control__elements">
    <div v-if="field.select_options.length === 0" class="control--messages">
      <p>{{ $t('formViewField.noSelectOptions') }}</p>
    </div>
    <div v-for="option in field.select_options" :key="option.id">
      <Checkbox
        :checked="value.findIndex((o) => o.id === option.id) !== -1"
        class="margin-bottom-1"
        @input=";[touch(), toggleValue(option.id, value)]"
        >{{ option.value }}</Checkbox
      >
    </div>
    <div v-if="!required" class="margin-top-1">
      <button
        type="button"
        class="form-view__clear-value"
        :aria-label="$t('formViewField.clearValueFor', { name: questionName })"
        @click=";[touch(), clear(value)]"
      >
        {{ $t('formViewField.clearValue') }}
      </button>
    </div>
    <div v-show="touched && !valid" class="error">
      {{ error }}
    </div>
  </div>
</template>

<script>
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import multipleSelectField from '@baserow/modules/database/mixins/multipleSelectField'

export default {
  name: 'FormViewFieldMultipleSelectCheckboxes',
  mixins: [rowEditField, multipleSelectField],
  emits: ['update'],
  methods: {
    toggleValue(id, oldValue) {
      const index = oldValue.findIndex((option) => option.id === id)

      if (index === -1) {
        this.updateValue(id, oldValue)
      } else {
        this.removeValue(null, oldValue, id)
      }
    },
    clear(oldValue) {
      const newValue = []

      if (JSON.stringify(newValue) !== JSON.stringify(oldValue)) {
        this.$emit('update', newValue, oldValue)
      }
    },
  },
}
</script>
