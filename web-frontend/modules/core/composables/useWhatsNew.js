import { computed } from 'vue'

import { useUserPreference } from '@baserow/modules/core/composables/useUserPreference'
import { WHATS_NEW_RELEASES } from '@baserow/modules/core/whatsNew'

const LATEST_RELEASE = WHATS_NEW_RELEASES[0]

/**
 * Whether the user has seen the features of the newest release. Seen features
 * are stored in the `whats_new_seen` user preference, so they follow the user
 * across devices. Older releases stay on the What's new page, but only the
 * newest one is announced.
 */
export function useWhatsNew() {
  const seen = useUserPreference('whats_new_seen', [])

  const unseenFeatures = computed(() => {
    const seenIds = new Set(seen.value)
    return LATEST_RELEASE.features.filter((feature) => !seenIds.has(feature.id))
  })

  /**
   * Marks the features of the newest release as seen. The whole list is sent
   * because the store shows it right away, the backend adds it to the stored
   * ids, so another tab's ids aren't lost.
   */
  function markLatestSeen() {
    if (unseenFeatures.value.length) {
      // The backend accepts and keeps at most 200 ids.
      seen.value = [
        ...seen.value,
        ...unseenFeatures.value.map((feature) => feature.id),
      ].slice(-200)
    }
  }

  return {
    latestRelease: LATEST_RELEASE,
    hasUnseen: computed(() => unseenFeatures.value.length > 0),
    markLatestSeen,
  }
}
