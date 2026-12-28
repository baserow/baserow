import {
  computed,
  inject,
  onBeforeUnmount,
  onMounted,
  ref,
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
 * Native labels target the first control. Nested groups are targets only while
 * unlabelled, so changing a label never requires remounting or reassigning IDs.
 */
export function provideFormGroup(id, getState) {
  const parent = inject(formGroup, null)
  const state = computed(getState)
  const targets = shallowReactive(new Set())
  const first = computed(() => {
    for (const target of targets) {
      if (target.value) return target.value
    }
    return undefined
  })

  const inheritedId = parent?.register(
    computed(() => !state.value.labelId && first.value)
  )
  // Reserve the first ID before children render to keep SSR and hydration in sync.
  const primaryId = (!state.value.labelId && inheritedId) || id
  const outer = computed(() => (state.value.labelId ? null : parent))
  provide(formGroup, {
    get labelId() {
      return state.value.labelId || outer.value?.labelId
    },
    get invalid() {
      return state.value.invalid || outer.value?.invalid
    },
    descriptions(invalid) {
      return [
        outer.value?.descriptions(invalid),
        state.value.describedBy,
        invalid && state.value.errorId,
        state.value.warningId,
      ]
        .filter(Boolean)
        .join(' ')
    },
    register(target) {
      const fallback = targets.size === 0 ? primaryId : undefined
      targets.add(target)
      onBeforeUnmount(() => targets.delete(target))
      return fallback
    },
  })
  // Before hydration the label renders first. Once mounted, only point at
  // a registered target, including when a conditional editor is removed.
  const initialId = ref(id)
  onMounted(() => {
    initialId.value = undefined
  })
  return computed(() => first.value || initialId.value)
}

// Teleport changes the DOM parent, but Vue still inherits the opener's group.
export function isolateFormGroup() {
  provide(formGroup, null)
}

export function useFormLabelId() {
  const group = inject(formGroup, null)
  return computed(() => group?.labelId)
}

// A valid row in a composite field keeps the hint without its siblings' error.
export function useFormHint() {
  const group = inject(formGroup, null)
  return computed(() => group?.descriptions(false))
}

/** Bind these attributes to the interactive element, never its layout wrapper. */
export function useFormControl(props, errorId) {
  const group = inject(formGroup, null)
  isolateFormGroup()
  const id = computed(() => props.id || fallbackId)
  const fallbackId = group && (group.register(id) || useId())

  return computed(() => {
    // A control with its own validation can be valid even if a sibling isn't.
    const hasError = props.error ?? group?.invalid
    const invalid = props.ariaInvalid ?? (hasError ? true : undefined)
    const showError = invalid && invalid !== 'false'
    const labelledBy =
      props.ariaLabelledby || (!props.ariaLabel && group?.labelId)
    const label = props.ariaLabel || (!labelledBy && props.label)
    const describedBy = joinIds(
      props.ariaDescribedby,
      group?.descriptions(showError),
      showError && props.errorDescriptionId,
      showError && errorId
    )

    // Editors such as ProseMirror stringify undefined attributes.
    const attrs = {}
    if (id.value) attrs.id = id.value
    if (label) attrs['aria-label'] = label
    if (labelledBy) attrs['aria-labelledby'] = labelledBy
    if (invalid != null) attrs['aria-invalid'] = String(invalid)
    if (describedBy) attrs['aria-describedby'] = describedBy
    return attrs
  })
}
