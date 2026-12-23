import { reactive } from 'vue'
import ViewService from '@baserow/modules/database/services/view'
import { notifyIf } from '@baserow/modules/core/utils/error'

// Keyed by field and row rather than kept per component, because the grid
// swaps an unselected cell for its own component on the first click and that
// remount would drop a flag held in `data`.
const linksInFlight = reactive(new Set())

/**
 * A publicly shared view lists an edit row field without its links. There the
 * visitor asks for a short-lived link per row on click instead.
 */
export default {
  computed: {
    isPublicView() {
      return this.$store.getters['page/view/public/getIsPublic']
    },
    publicEditLinkKey() {
      return `${this.field.id}:${this.row?.id}`
    },
    openingPublicEditLink() {
      return linksInFlight.has(this.publicEditLinkKey)
    },
  },
  methods: {
    async openPublicEditLink() {
      const key = this.publicEditLinkKey
      if (linksInFlight.has(key)) {
        return
      }

      // Opened while the click is being handled, because a browser may block
      // a tab that is opened after the request returns.
      const tab = window.open('', '_blank')
      if (tab) {
        // Not `noopener`, that makes `window.open` return null. Without this, a
        // page the form redirects to could navigate the public view.
        tab.opener = null
      }
      linksInFlight.add(key)
      try {
        const { data } = await ViewService(
          this.$client
        ).createPublicRowEditLink(
          this.$route.params.slug,
          this.field.id,
          this.row.id,
          this.$store.getters['page/view/public/getAuthToken']
        )
        if (tab) {
          tab.location = data.url
        } else {
          window.location = data.url
        }
      } catch (error) {
        tab?.close()
        // The shared handler stays quiet on a 429, so a refused click would
        // otherwise look like a click that did nothing.
        if (error.handler?.isTooManyRequests?.()) {
          this.$store.dispatch('toast/error', {
            title: this.$t('editRowLink.rateLimitedTitle'),
            message: this.$t('editRowLink.rateLimitedMessage'),
          })
        } else {
          notifyIf(error, 'view')
        }
      } finally {
        linksInFlight.delete(key)
      }
    },
  },
}
