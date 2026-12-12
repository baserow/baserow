import formElement from '@baserow/modules/builder/mixins/formElement'
import { changeSelection } from '@baserow/modules/builder/composables/useFormElement'

export default {
  mixins: [formElement],
  methods: {
    onSelectionChange(value) {
      return changeSelection(this, value)
    },
  },
}
