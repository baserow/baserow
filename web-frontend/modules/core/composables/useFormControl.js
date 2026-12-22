import {
  computed,
  inject,
  onBeforeUnmount,
  provide,
  shallowReactive,
  useId,
} from 'vue'

const formGroup = Symbol('formGroup')

// Consume these as props so they reach the control, never its layout wrapper.
export const formControlProps = {
  id: { type: String, default: undefined },
  ariaLabel: { type: String, default: undefined },
  ariaLabelledby: { type: String, default: undefined },
  ariaDescribedby: { type: String, default: undefined },
  ariaInvalid: { type: [Boolean, String], default: undefined },
  errorDescriptionId: { type: String, default: undefined },
}

function joinIds(...ids) {
  const tokens = ids.filter(Boolean).join(' ').split(/\s+/).filter(Boolean)
  return [...new Set(tokens)].join(' ') || undefined
}

/**
 * A label targets the first control for native click handling. Each sibling
 * keeps its own ID even if the first control disappears. An unlabelled wrapper
 * (e.g. PasswordInput) contributes its messages to the outer field.
 */
export function provideFormGroup(id, getState) {
  const parent = inject(formGroup, null)
  const controls = shallowReactive([])
  const state = computed(getState)

  const group = {
    get labelId() {
      return state.value.labelId || parent?.labelId
    },
    get describedBy() {
      return joinIds(
        !state.value.labelId && parent?.describedBy,
        state.value.describedBy
      )
    },
    get invalid() {
      return state.value.invalid || (!state.value.labelId && parent?.invalid)
    },
    register(props) {
      if (!state.value.labelId && parent) {
        return parent.register(props)
      }
      const fallbackId = controls.length ? useId() : id
      const controlId = computed(() => props.id || fallbackId)
      controls.push(controlId)
      onBeforeUnmount(() => controls.splice(controls.indexOf(controlId), 1))
      return controlId
    },
  }
  provide(formGroup, group)
  return computed(() => controls[0]?.value || id)
}

/** Bind the result to the actual input, textarea, or other interactive element. */
export function useFormControl(props) {
  const group = inject(formGroup, null)
  // Controls inside a popup or suffix belong to their own field.
  provide(formGroup, null)
  const id = group?.register(props)

  return computed(() => {
    const invalid = props.error || group?.invalid
    const labelledBy =
      props.ariaLabelledby || (!props.ariaLabel && group?.labelId)
    return {
      id: props.id || id?.value,
      'aria-label':
        props.ariaLabel || (!labelledBy && props.label) || undefined,
      'aria-labelledby': labelledBy || undefined,
      'aria-invalid': invalid || props.ariaInvalid,
      'aria-describedby': joinIds(
        props.ariaDescribedby,
        group?.describedBy,
        invalid && props.errorDescriptionId
      ),
    }
  })
}
