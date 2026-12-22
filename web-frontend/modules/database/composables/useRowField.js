import { useId } from 'vue'
import { provideFormGroup } from '@baserow/modules/core/composables/useFormControl'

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
