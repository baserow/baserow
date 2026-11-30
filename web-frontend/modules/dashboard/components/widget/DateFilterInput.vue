<template>
  <div @pointerdown.stop @mousedown.stop>
    <FormInput
      :model-value="draft"
      :error="touched && !valid"
      :placeholder="$t('humanDateFormat.yyyy-mm-dd')"
      icon-left="iconoir-calendar"
      autocomplete="off"
      @update:model-value="update"
      @focus="openCalendar"
      @click="openCalendar"
      @blur="finishEditing"
      @keydown.enter.prevent="finishEditing"
      @keydown.esc="calendar.hide()"
    >
      <template #suffix>
        <ButtonText
          v-if="draft || modelValue"
          button-type="button"
          type="secondary"
          size="small"
          icon="iconoir-cancel"
          :aria-label="$t('textFilterWidget.clear')"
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
          :open-date="pickerDate || new Date()"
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

const props = defineProps({
  modelValue: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])
const { datePickerLanguage } = useDatePickerLanguage()

const calendar = ref(null)
const draft = ref(props.modelValue || '')
const touched = ref(false)
const format = 'YYYY-MM-DD'
const valid = computed(() => {
  if (!draft.value) return true
  const date = moment.utc(draft.value, format, true)
  return date.isValid() && date.year() > 0
})
// The calendar uses browser-local days. Keep the selected day independent
// of the timezone used to compare the target field's timestamps.
const pickerDate = computed(() =>
  props.modelValue ? moment(props.modelValue, format, true).toDate() : null
)
watch(
  () => props.modelValue,
  (value) => {
    draft.value = value || ''
    touched.value = false
  }
)

function openCalendar(event) {
  if (!calendar.value.open) {
    calendar.value.show(event.target, 'bottom', 'left', 0)
  }
}

function update(value) {
  draft.value = value
  touched.value = false
  if (value && valid.value) emit('update:modelValue', value)
}
function clear() {
  draft.value = ''
  touched.value = false
  emit('update:modelValue', '')
}
function finishEditing() {
  touched.value = true
  if (!draft.value && props.modelValue) clear()
  calendar.value?.hide()
}
function chooseDate(date) {
  update(moment(date).format(format))
  calendar.value?.hide()
}
</script>
