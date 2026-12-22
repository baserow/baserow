<template>
  <FormElement
    :error="hasError"
    class="control"
    :class="{
      'control--horizontal':
        horizontal || horizontalNarrow || horizontalVariable,
      'control--horizontal-narrow': horizontalNarrow,
      'control--horizontal-variable': horizontalVariable,
      'control--messages': hasMessages,
      'control--after-input': hasAfterInputSlot,
      'control--error': hasError,
    }"
  >
    <label
      v-if="label && !hasLabelSlot"
      :for="forInput"
      class="control__label"
      :class="{ 'control__label--small': smallLabel }"
    >
      <span :id="labelId">{{ label }}</span>
      <span v-if="!required" class="control__required">
        {{ $t('common.optional') }}
      </span>
      <template v-if="helpIconTooltip">
        <span :id="tooltipId" hidden>{{ helpIconTooltip }}</span>
        <HelpIcon
          :tooltip="helpIconTooltip"
          tooltip-content-type="plain"
          :tooltip-content-classes="[
            'tooltip__content--expandable',
            'tooltip__content--expandable-plain-text',
          ]"
          icon="iconoir-info-circle"
        />
      </template>
      <span v-if="$slots['after-label']" class="control__after-label">
        <slot name="after-label" />
      </span>
    </label>

    <label
      v-else-if="hasLabelSlot"
      :for="forInput"
      class="control__label"
      :class="{ 'control__label--small': smallLabel }"
    >
      <span :id="labelId"><slot name="label"></slot></span>
      <span v-if="$slots['after-label']" class="control__after-label">
        <slot name="after-label" />
      </span>
    </label>

    <div v-if="protectedEdit && !protectedEditValue">
      <a @click="enableProtectedEdit">{{ $t('formGroup.protectedField') }}</a>
    </div>

    <div v-else class="control__wrapper">
      <div
        class="control__elements"
        :class="{ 'control__elements--flex': $slots['after-input'] }"
      >
        <div class="control__elements-wrapper"><slot /></div>

        <div v-if="protectedEdit && protectedEditValue" class="margin-top-1">
          <a @click="disableProtectedEdit">
            {{ $t('formGroup.cancelProtectedField') }}
          </a>
        </div>

        <slot name="after-input"></slot>
      </div>

      <div v-if="hasMessages" class="control__messages">
        <div v-if="showHelper" :id="helperId" class="control__helper-text">
          {{ helperText }}
          <slot v-if="hasHelperSlot" name="helper" />
        </div>

        <div v-if="showError" :id="errorId" class="control__messages--error">
          <slot v-if="hasErrorSlot" name="error" />
          <template v-else-if="errorMessage">{{ errorMessage }}</template>
        </div>

        <div
          v-if="hasWarningSlot"
          :id="warningId"
          class="control__messages--warning"
        >
          <slot name="warning" />
        </div>
      </div>
    </div>
  </FormElement>
</template>

<script setup>
import { useId } from 'vue'
import { provideFormGroup } from '@baserow/modules/core/composables/useFormControl'

// Props
const props = defineProps({
  /**
   * Must be set to true to display the error slot.
   */
  error: Boolean,
  /**
   * Shorthand when you don't need a specific error display.
   */
  errorMessage: { type: String, default: '' },
  /**
   * The label of the form group.
   */
  label: { type: String, default: null },
  /**
   * Whether the label should be displayed as a small label.
   */
  smallLabel: Boolean,
  /**
   * If true the label and the input will be displayed horizontally.
   */
  horizontal: Boolean,
  /**
   * If true the label and the input will be displayed horizontally but in a narrow
   * space.
   */
  horizontalNarrow: Boolean,
  /**
   * If true the label and the input will be displayed horizontally but with closer spacing.
   */
  horizontalVariable: Boolean,
  /**
   * Whether the label is required. (if false that will display an 'optional' label)
   */
  required: Boolean,
  /**
   * The helper text of the form group.
   */
  helperText: { type: String, default: null },
  helpIconTooltip: { type: String, default: '' },
  /**
   * If set to `true`, then it's not possible to change the value unless the user
   * clicks a link first.
   */
  protectedEdit: Boolean,
})

// Emit
const emit = defineEmits(['enabled-protected-edit', 'disable-protected-edit'])

const id = useId()
const labelId = `${id}-label`
const helperId = `${id}-helper`
const tooltipId = `${id}-tooltip`
const errorId = `${id}-error`
const warningId = `${id}-warning`

// Legacy controls such as the formula editor still inject the target directly.
provide('forInput', id)

// Reactive state
const protectedEditValue = ref(false)

// Slots
const slots = useSlots()

// Computed
const hasError = computed(
  () => Boolean(props.error) || Boolean(props.errorMessage)
)

// Conditional slots can appear without a prop change. Keep the DOM and the
// IDs provided to descendants in sync even when a wrapped input does not render.
const hasHelperSlot = ref(false)
const hasWarningSlot = ref(false)
const hasErrorSlot = ref(false)
const hasLabelSlot = ref(false)
function updateSlots() {
  hasHelperSlot.value = Boolean(slots.helper)
  hasWarningSlot.value = Boolean(slots.warning)
  hasErrorSlot.value = Boolean(slots.error)
  hasLabelSlot.value = Boolean(slots.label)
}
updateSlots()
onBeforeUpdate(updateSlots)

const hasAfterInputSlot = computed(() => Boolean(slots['after-input']))
const showHelper = computed(() => props.helperText || hasHelperSlot.value)
const showError = computed(
  () => hasError.value && (hasErrorSlot.value || props.errorMessage)
)
const hasMessages = computed(
  () => showHelper.value || showError.value || hasWarningSlot.value
)

const forInput = provideFormGroup(id, () => ({
  labelId: props.label || hasLabelSlot.value ? labelId : undefined,
  invalid: hasError.value,
  describedBy: [
    props.label && !hasLabelSlot.value && props.helpIconTooltip && tooltipId,
    showHelper.value && helperId,
    showError.value && errorId,
    hasWarningSlot.value && warningId,
  ]
    .filter(Boolean)
    .join(' '),
}))

// Methods
function enableProtectedEdit() {
  protectedEditValue.value = true
  emit('enabled-protected-edit')
}

function disableProtectedEdit() {
  protectedEditValue.value = false
  emit('disable-protected-edit')
}
</script>
