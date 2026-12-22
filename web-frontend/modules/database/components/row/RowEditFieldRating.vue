<template>
  <div
    v-bind="fieldAttrs(touched && !valid)"
    role="group"
    class="control__elements"
  >
    <div class="field-rating">
      <Rating
        :rating-style="field.style"
        :color="field.color"
        :value="value"
        :max-value="field.max_value"
        :read-only="readOnly"
        @update="update"
      />
    </div>
    <div v-show="touched && !valid" :id="errorId" class="error">
      {{ getError() }}
    </div>
  </div>
</template>

<script>
import { useRowFieldControl } from '@baserow/modules/database/composables/useRowField'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'

import Rating from '@baserow/modules/database/components/Rating'

export default {
  components: { Rating },
  mixins: [rowEditField],
  emits: ['update'],
  setup: useRowFieldControl,
  methods: {
    update(newValue) {
      this.$emit('update', newValue, this.value)
    },
  },
}
</script>
