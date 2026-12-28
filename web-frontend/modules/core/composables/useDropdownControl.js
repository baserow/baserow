import { computed } from 'vue'
import {
  formControlProps,
  useFormControl,
} from '@baserow/modules/core/composables/useFormControl'

export const dropdownControlProps = {
  ...formControlProps,
  error: { type: Boolean, default: undefined },
}

// The trigger keeps its ID. Opening a searchable dropdown transfers keyboard
// focus to the search input, which needs the same name and validation state.
export function useDropdownControl(props) {
  const controlAttrs = useFormControl(props)
  const searchAttrs = computed(() => {
    const { id, ...attrs } = controlAttrs.value
    return attrs
  })
  // Keep the description on a single element while the search is focused.
  function getTriggerAttrs(searchOpen) {
    return searchOpen ? { id: controlAttrs.value.id } : controlAttrs.value
  }
  return { getTriggerAttrs, searchAttrs }
}
