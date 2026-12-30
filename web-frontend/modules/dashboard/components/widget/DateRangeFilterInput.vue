<template>
  <div @pointerdown.stop @mousedown.stop>
    <div class="form-input">
      <button
        v-bind="controlAttrs"
        ref="trigger"
        type="button"
        class="dashboard-date-range__trigger"
        aria-haspopup="dialog"
        :aria-expanded="!!context?.open"
        :title="displayValue"
        @click="context.toggle(trigger, 'bottom', 'left', 4)"
      >
        <i class="iconoir-calendar form-input__icon-left" aria-hidden="true" />
        <span>{{ displayValue || $t('dateFilterWidget.selectRange') }}</span>
      </button>
      <div v-if="canClear || $slots.suffix" class="form-input__suffix">
        <ButtonText
          v-if="canClear"
          button-type="button"
          type="secondary"
          size="small"
          icon="iconoir-cancel"
          :aria-label="$t('textFilterWidget.clear')"
          @click.stop="clear"
        />
        <slot name="suffix" />
      </div>
    </div>
    <Context
      ref="context"
      role="dialog"
      :aria-label="$t('dateFilterWidget.range')"
      class="dashboard-date-range__context"
      @shown="fields?.focus()"
      @keydown.esc.stop.prevent="close"
    >
      <div
        v-if="context?.open"
        ref="fields"
        class="dashboard-date-range__fields"
        tabindex="-1"
      >
        <FormGroup
          small-label
          required
          :label="$t('dateFilterWidget.startDate')"
        >
          <DateFilterInput
            :model-value="modelValue?.start"
            :date-format="dateFormat"
            :open-date="draft.end || ''"
            :clear-label="$t('dateFilterWidget.clearStartDate')"
            @draft="update('start', $event)"
          />
        </FormGroup>
        <FormGroup
          small-label
          required
          :label="$t('dateFilterWidget.endDate')"
          :error-message="reversed ? $t('dateFilterWidget.reversedRange') : ''"
        >
          <DateFilterInput
            :model-value="modelValue?.end"
            :date-format="dateFormat"
            :open-date="draft.start || ''"
            :clear-label="$t('dateFilterWidget.clearEndDate')"
            @draft="update('end', $event)"
          />
        </FormGroup>
      </div>
    </Context>
  </div>
</template>

<script setup>
import {
  formControlProps,
  useFormControl,
} from '@baserow/modules/core/composables/useFormControl'
import DateFilterInput from '@baserow/modules/dashboard/components/widget/DateFilterInput'
import { formatDateFilterValue } from '@baserow/modules/dashboard/utils/widgetFilters'

const props = defineProps({
  ...formControlProps,
  modelValue: { type: [String, Object], default: '' },
  dateFormat: { type: String, default: 'ISO' },
})
const emit = defineEmits(['update:modelValue'])
const trigger = ref(null)
const fields = ref(null)
const context = ref(null)
const controlAttrs = useFormControl(props)
const draft = reactive({ start: '', end: '' })
const reversed = computed(
  () => draft.start && draft.end && draft.start > draft.end
)
const displayValue = computed(() =>
  formatDateFilterValue(props.modelValue, props.dateFormat)
)
const canClear = computed(
  () => props.modelValue || draft.start !== '' || draft.end !== ''
)

// Match each input's draft when it is reformatted, remounted or updated remotely.
// A change to the other bound must preserve the text currently being edited.
for (const endpoint of ['start', 'end']) {
  watch(
    [
      () => props.modelValue?.[endpoint],
      () => props.dateFormat,
      () => context.value?.open,
    ],
    ([value]) => {
      draft[endpoint] = value || ''
    },
    { immediate: true }
  )
}

function update(endpoint, value) {
  draft[endpoint] = value
  if (draft.start && draft.end && !reversed.value) {
    emit('update:modelValue', { start: draft.start, end: draft.end })
  }
}

function close() {
  context.value.hide()
  trigger.value.focus()
}

function clear() {
  close()
  emit('update:modelValue', '')
}
</script>
