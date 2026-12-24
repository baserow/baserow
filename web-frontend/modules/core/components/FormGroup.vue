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
      'control--after-input': $slots['after-input'],
      'control--error': hasError,
    }"
  >
    <component
      :is="hasSlot['after-label'] ? 'div' : 'label'"
      v-if="label || hasSlot.label"
      :for="hasSlot['after-label'] ? undefined : forInput"
      class="control__label"
      :class="{ 'control__label--small': smallLabel }"
    >
      <span v-if="hasSlot['after-label']">
        <label :id="labelId" :for="forInput"
          ><slot name="label">{{ label }}</slot></label
        >
      </span>
      <span v-else-if="hasSlot.label" :id="labelId"><slot name="label" /></span>
      <span v-else :id="labelId">{{ label }}</span>
      <span v-if="showOptional" :id="optionalId" class="control__required">
        {{ $t('common.optional') }}
      </span>
      <template v-if="showTooltip">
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
      <span v-if="hasSlot['after-label']" class="control__after-label">
        <slot name="after-label" />
      </span>
    </component>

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
          <slot v-if="hasSlot.helper" name="helper" />
        </div>

        <div v-if="showError" :id="errorId" class="control__messages--error">
          <slot name="error">{{ errorMessage }}</slot>
        </div>

        <div
          v-if="hasSlot.warning"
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
const optionalId = `${id}-optional`
const helperId = `${id}-helper`
const tooltipId = `${id}-tooltip`
const errorId = `${id}-error`
const warningId = `${id}-warning`

// Reactive state
const protectedEditValue = ref(false)

// Slots
const slots = useSlots()

// Computed
const hasError = computed(
  () => Boolean(props.error) || Boolean(props.errorMessage)
)

// Vue updates slots in place. Mirror just their presence so wrapped controls
// also update when a conditional slot appears or disappears.
const hasSlot = reactive({})
function updateSlots() {
  for (const name of ['label', 'after-label', 'helper', 'warning', 'error']) {
    hasSlot[name] = Boolean(slots[name])
  }
}
updateSlots()
onBeforeUpdate(updateSlots)

const showOptional = computed(() => !props.required && !hasSlot.label)
const showTooltip = computed(
  () => props.label && !hasSlot.label && props.helpIconTooltip
)
const showHelper = computed(() => props.helperText || hasSlot.helper)
const showError = computed(
  () => hasError.value && (hasSlot.error || props.errorMessage)
)
const hasMessages = computed(
  () => showHelper.value || showError.value || hasSlot.warning
)

// Keep after-label actions outside the native label. Without a target, clicking
// the label would activate the first nested button.
const forInput = provideFormGroup(id, () => ({
  labelId:
    props.label || hasSlot.label
      ? [labelId, showOptional.value && optionalId].filter(Boolean).join(' ')
      : undefined,
  invalid: hasError.value,
  describedBy: [showTooltip.value && tooltipId, showHelper.value && helperId]
    .filter(Boolean)
    .join(' '),
  errorId: showError.value && errorId,
  warningId: hasSlot.warning && warningId,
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
