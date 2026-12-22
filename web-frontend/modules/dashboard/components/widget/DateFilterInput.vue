<template>
  <div @pointerdown.stop @mousedown.stop>
    <FormInput
      :model-value="draft"
      :error="(touched && !valid) || undefined"
      :placeholder="
        $t('humanDateFormat.' + getDateHumanReadableFormat(dateFormat))
      "
      icon-left="iconoir-calendar"
      autocomplete="off"
      @update:model-value="update"
      @focus="openCalendar"
      @click="openCalendar"
      @blur="finishEditing"
      @keydown.enter.prevent="finishEditing"
      @keydown.esc="calendar.hide()"
    >
      <template v-if="draft || $slots.suffix" #suffix>
        <ButtonText
          v-if="draft"
          button-type="button"
          type="secondary"
          size="small"
          icon="iconoir-cancel"
          :aria-label="clearLabel || $t('textFilterWidget.clear')"
          @click.stop="clear"
        />
        <slot name="suffix" />
      </template>
    </FormInput>
    <Context ref="calendar" class="datepicker-context" @mousedown.prevent>
      <ClientOnly>
        <DatePicker
          inline
          monday-first
          :model-value="pickerDate"
          :open-date="pickerDate || calendarStart"
          :language="datePickerLanguage"
          class="datepicker"
          @update:model-value="chooseDate"
        />
      </ClientOnly>
    </Context>
  </div>
</template>

<script setup>
import moment from '@baserow/modules/core/moment'
import { useDatePickerLanguage } from '@baserow/modules/core/composables/useDatePickerLanguage'
import {
  getDateHumanReadableFormat,
  getDateMomentFormat,
} from '@baserow/modules/database/utils/date'
import { formatDateFilterValue } from '@baserow/modules/dashboard/utils/widgetFilters'

const props = defineProps({
  modelValue: { type: String, default: '' },
  dateFormat: { type: String, default: 'ISO' },
  clearLabel: { type: String, default: null },
  openDate: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'draft'])
const { datePickerLanguage } = useDatePickerLanguage()

const calendar = ref(null)
const draft = ref('')
const touched = ref(false)
const inputFormat = computed(() => getDateMomentFormat(props.dateFormat))
const parsed = computed(() => moment.utc(draft.value, inputFormat.value, true))
const valid = computed(
  () => !draft.value || (parsed.value.isValid() && parsed.value.year() > 0)
)
// The calendar uses browser-local days. Keep the selected day independent
// of the timezone used to compare the target field's timestamps.
const pickerDate = computed(() =>
  draft.value && valid.value
    ? moment(draft.value, inputFormat.value, true).toDate()
    : null
)
const calendarStart = computed(() =>
  props.openDate
    ? moment(props.openDate, 'YYYY-MM-DD', true).toDate()
    : new Date()
)
watch(
  [() => props.modelValue, () => props.dateFormat],
  ([value, dateFormat]) => {
    draft.value = formatDateFilterValue(value, dateFormat)
    touched.value = false
  },
  { immediate: true }
)

function openCalendar(event) {
  if (!calendar.value.open) {
    calendar.value.show(event.target, 'bottom', 'left', 0)
  }
}

function update(value) {
  draft.value = value
  touched.value = false
  const day = value && valid.value ? parsed.value.format('YYYY-MM-DD') : ''
  // A range needs to know when its other endpoint is unfinished or invalid.
  emit('draft', valid.value ? day : null)
  if (day) emit('update:modelValue', day)
}
function clear() {
  draft.value = ''
  touched.value = false
  emit('draft', '')
  emit('update:modelValue', '')
}
function finishEditing() {
  touched.value = true
  if (!draft.value && props.modelValue) clear()
  calendar.value?.hide()
}
function chooseDate(date) {
  update(moment(date).format(inputFormat.value))
  calendar.value?.hide()
}
</script>
