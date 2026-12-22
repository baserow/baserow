/**
 * Read the rendered title and message, excluding dismiss and action buttons.
 * Slot content can change in place, e.g. an undo toast finishing its work.
 */
export default {
  inject: {
    announcementScope: { default: null },
  },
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
  beforeUnmount() {
    this.cancelAnnouncement?.()
  },
  methods: {
    announceNotification() {
      const mode = this.announcement ?? this.defaultAnnouncement
      if (
        mode === 'off' ||
        this.loading ||
        this.$el.closest('[hidden], [inert], [aria-hidden="true"]') ||
        this.$attrs['aria-live'] ||
        ['status', 'alert'].includes(this.$attrs.role)
      ) {
        this.cancelAnnouncement?.()
        this.lastAnnouncement = ''
        return
      }
      const message = [this.$refs.title, this.$refs.message]
        .map((el) => el?.textContent.trim())
        .filter(Boolean)
        .join(' ')
      if (message !== this.lastAnnouncement) {
        this.cancelAnnouncement?.()
        this.cancelAnnouncement = this.$announcer?.announce(message, {
          urgent: mode === 'assertive',
          source: this.$el,
          scope: this.announcementScope,
        })
        this.lastAnnouncement = message
      }
    },
  },
}
