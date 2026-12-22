import { useId } from 'vue'
import {
  provideFormGroup,
  useFormControl,
} from '@baserow/modules/core/composables/useFormControl'

// Row modals and public forms render the same editors under different labels.
export function provideRowField(props) {
  const id = useId()
  const labelId = `${id}-label`
  const descriptionId = `${id}-description`
  const inputId = provideFormGroup(id, () => ({
    labelId,
    describedBy: props.field.description ? descriptionId : undefined,
  }))
  return { inputId, labelId, descriptionId }
}

// Composite editors render their own error outside a FormGroup.
export function useRowFieldControl(props) {
  const errorId = useId()
  const attrs = useFormControl({
    get label() {
      return props.field.name
    },
  })
  function fieldAttrs(invalid) {
    // ProseMirror stringifies even undefined attributes on the editor.
    const control = Object.fromEntries(
      Object.entries(attrs.value).filter(([, value]) => value != null)
    )
    if (invalid) {
      control['aria-invalid'] = 'true'
      control['aria-describedby'] = [control['aria-describedby'], errorId]
        .filter(Boolean)
        .join(' ')
    }
    return control
  }
  return { errorId, fieldAttrs }
}
