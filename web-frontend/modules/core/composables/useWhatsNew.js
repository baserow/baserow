import { computed } from 'vue'

import { useUserPreference } from '@baserow/modules/core/composables/useUserPreference'
import { WHATS_NEW_RELEASES } from '@baserow/modules/core/whatsNew'

const FEATURES = WHATS_NEW_RELEASES.flatMap((release) =>
  release.features.map((feature) => ({ ...feature, release }))
)
const FEATURE_IDS = new Set(FEATURES.map((feature) => feature.id))

/**
 * The What's new features with the ones the user hasn't seen yet. Seen features
 * are stored in the `whats_new_seen` user preference, so they follow the user
 * across devices.
 */
export function useWhatsNew() {
  const seen = useUserPreference('whats_new_seen', [])

  const unseenFeatures = computed(() => {
    const seenIds = new Set(seen.value)
    return FEATURES.filter((feature) => !seenIds.has(feature.id))
  })

  /**
   * Adds the given feature ids to the seen ones. Ids of features that no longer
   * ship are dropped, so the stored list can't grow forever.
   */
  function markSeen(ids) {
    const next = [...new Set([...seen.value, ...ids])].filter((id) =>
      FEATURE_IDS.has(id)
    )
    if (next.join() !== seen.value.join()) {
      seen.value = next
    }
  }

  return {
    features: FEATURES,
    unseenFeatures,
    unseenCount: computed(() => unseenFeatures.value.length),
    seenIds: computed(() => new Set(seen.value)),
    markSeen,
  }
}
