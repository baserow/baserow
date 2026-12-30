import gridField from '@baserow/modules/database/mixins/gridField'
import gridFieldInput from '@baserow/modules/database/mixins/gridFieldInput'

/** Plain text inputs that mount only when their cell enters edit mode. */
export default {
  mixins: [gridField, gridFieldInput],
  methods: {
    afterEdit(event, value) {
      // gridFieldInput starts replacement with an empty string on a printable
      // key. Firefox sends that key to the old target, Chromium to the new
      // input. Insert it once here and leave IME composition to the browser.
      if (
        value === '' &&
        event?.type === 'keydown' &&
        event.cancelable &&
        !event.defaultPrevented &&
        !event.isComposing &&
        event.keyCode !== 229
      ) {
        event.preventDefault()
        this.copy = event.key
      }
      this.$nextTick(() => {
        const input = this.$refs.input
        if (input) {
          input.focus()
          input.setSelectionRange(input.value.length, input.value.length)
        }
      })
    },
  },
}
