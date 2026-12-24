<template>
  <div
    class="control__elements"
    :role="group ? 'group' : undefined"
    v-bind="group ? controlAttrs : undefined"
  >
    <slot
      :control-attrs="controlAttrs"
      :invalid="!!error"
      :error-id="errorId"
    />
    <div v-if="error" :id="errorId" class="error">{{ error }}</div>
  </div>
</template>

<script setup>
import { useId } from 'vue'
import {
  formControlProps,
  useFormControl,
} from '@baserow/modules/core/composables/useFormControl'

// Composite fields are labelled as a group. Single controls receive the same
// attributes via the slot, on their dropdown or editable surface.
const props = defineProps({
  ...formControlProps,
  group: Boolean,
  label: { type: String, default: undefined },
  error: { type: String, default: null },
})
const errorId = useId()
const controlAttrs = useFormControl(props, errorId)
</script>
