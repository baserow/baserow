<template>
  <div class="control__elements">
    <label
      class="field-boolean__checkbox"
      :class="{ active: value, 'field-boolean__checkbox--disabled': readOnly }"
    >
      <input
        v-pre-hydration-input
        class="field-boolean__checkbox-native"
        type="checkbox"
        :checked="!!value"
        :disabled="readOnly"
        :aria-label="questionName || field.name"
        @change="toggle(value)"
      />
      <i class="iconoir-check check field-boolean__checkbox-icon"></i>
    </label>
    <div v-show="touched && !valid" class="error">
      {{ error }}
    </div>
  </div>
</template>

<script>
import preHydrationInput from '@baserow/modules/core/directives/preHydrationInput'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'

export default {
  directives: { preHydrationInput },
  mixins: [rowEditField],
  emits: ['update'],
  methods: {
    toggle(value) {
      if (this.readOnly) {
        return
      }

      const oldValue = !!value
      const newValue = !value
      this.$emit('update', newValue, oldValue)
      this.touch()
    },
  },
}
</script>
