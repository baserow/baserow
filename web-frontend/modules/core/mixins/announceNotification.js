import { announce } from '@baserow/modules/core/utils/announcement'

/**
 * Read the rendered title and message, excluding dismiss and action buttons.
 * Slot content can change in place, e.g. an undo toast finishing its work.
 */
export default {
  props: {
    announcement: {
      type: String,
      default: null,
      validator: (value) => ['polite', 'assertive', 'off'].includes(value),
    },
  },
  mounted() {
    this.announceNotification()
  },
  updated() {
    this.announceNotification()
  },
  methods: {
    announceNotification() {
      const mode = this.announcement ?? this.defaultAnnouncement
      if (
        mode === 'off' ||
        this.loading ||
        this.$attrs['aria-live'] ||
        ['status', 'alert'].includes(this.$attrs.role)
      ) {
        this.lastAnnouncement = ''
        return
      }
      const message = [this.$refs.title, this.$refs.message]
        .map((el) => el?.textContent.trim())
        .filter(Boolean)
        .join(' ')
      if (message && message !== this.lastAnnouncement) {
        announce(message, { urgent: mode === 'assertive' })
      }
      this.lastAnnouncement = message
    },
  },
}
