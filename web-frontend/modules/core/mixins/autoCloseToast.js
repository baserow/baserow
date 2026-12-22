// Both ordinary and restore toasts must stay available during interaction.
export default {
  mounted() {
    this.scheduleClose()
  },
  beforeUnmount() {
    this.pauseClose()
  },
  methods: {
    pauseClose() {
      clearTimeout(this.closeTimer)
    },
    scheduleClose() {
      this.pauseClose()
      this.closeTimer = setTimeout(() => {
        if (!this.loading && !this.$el.matches(':focus-within, :hover')) {
          this.close()
        }
      }, 5000)
    },
  },
}
