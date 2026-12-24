<template>
  <RowFieldControl group :label="field.name" :error="visibleError">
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
  </RowFieldControl>
</template>

<script>
import RowFieldControl from '@baserow/modules/database/components/row/RowFieldControl'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'

import Rating from '@baserow/modules/database/components/Rating'

export default {
  components: { RowFieldControl, Rating },
  mixins: [rowEditField],
  emits: ['update'],
  methods: {
    update(newValue) {
      this.$emit('update', newValue, this.value)
    },
  },
}
</script>
