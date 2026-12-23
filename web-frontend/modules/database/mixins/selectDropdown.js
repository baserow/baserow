import { isPrintableUnicodeCharacterKeyPress } from '@baserow/modules/core/utils/events'

export default {
  methods: {
    toggleDropdown(value, query) {
      if (this.readOnly) {
        return
      }

      this.$refs.dropdown.toggle(this.$refs.dropdownLink, value, query)
    },
    hideDropdown() {
      this.$refs.dropdown.hide()
    },
    onCellKeyDown(event) {
      const { key } = event
      if (this.editing) {
        if (key === 'Escape') {
          this.hideDropdown()
        }
        return
      }
      if (
        key === 'Enter' ||
        key === 'F2' ||
        (key !== ' ' && isPrintableUnicodeCharacterKeyPress(event))
      ) {
        this.toggleDropdown()
      }
    },
    canSelectNext() {
      return !this.editing
    },
    canKeyboardShortcut() {
      return !this.editing
    },
  },
}
