<template>
  <div class="layout__col-2-scroll layout__col-2-scroll--white-background">
    <div class="whats-new">
      <div class="whats-new__head">
        <div>
          <h1 class="whats-new__title">{{ $t('whatsNew.title') }}</h1>
          <div v-if="view === 0" class="whats-new__subtitle">
            <span v-if="unseenCount" class="whats-new__unseen">{{
              $t('whatsNew.unseen', { count: unseenCount })
            }}</span>
            <span v-else class="whats-new__caught-up">
              <i class="iconoir-check-circle"></i>
              {{ $t('whatsNew.caughtUp') }}
            </span>
          </div>
          <div v-else class="whats-new__subtitle">
            {{ $t('whatsNew.allReleasesDescription') }}
          </div>
        </div>
        <SegmentControl
          v-model:active-index="view"
          class="whats-new__views"
          size="small"
          :segments="[
            { label: $t('whatsNew.latest') },
            { label: $t('whatsNew.allReleases') },
          ]"
        />
      </div>
      <WhatsNewStoryPlayer
        v-if="view === 0"
        :key="playlist.map((feature) => feature.id).join()"
        :features="playlist"
        :seen-ids="seenIds"
        @seen="markSeen([$event])"
        @ended="playlist = pickPlaylist()"
      />
      <WhatsNewTimeline v-else />
    </div>
  </div>
</template>

<script setup>
import { ref, shallowRef, watch } from 'vue'
import { createError, useNuxtApp, useRoute } from '#app'
import { useHead } from '#imports'

import { StoreItemLookupError } from '@baserow/modules/core/errors'
import WhatsNewStoryPlayer from '@baserow/modules/core/components/whatsNew/WhatsNewStoryPlayer'
import WhatsNewTimeline from '@baserow/modules/core/components/whatsNew/WhatsNewTimeline'
import { useWhatsNew } from '@baserow/modules/core/composables/useWhatsNew'

definePageMeta({
  layout: 'app',
  middleware: [
    'settings',
    'authenticated',
    'impersonate',
    'workspacesAndApplications',
  ],
})

const route = useRoute()
const { $i18n, $store } = useNuxtApp()

// The sidebar shows the workspace of the url, also after a reload.
try {
  await $store.dispatch(
    'workspace/selectById',
    parseInt(route.params.workspaceId, 10)
  )
} catch (error) {
  // Only an unknown workspace is a not found error.
  const notFound = error instanceof StoreItemLookupError
  throw createError({
    statusCode: notFound ? 404 : 400,
    message: notFound ? 'Workspace not found.' : 'Error loading the page.',
    data: { report: false },
    fatal: true,
  })
}

const { features, unseenFeatures, unseenCount, seenIds, markSeen } =
  useWhatsNew()

// The story plays the 4 newest unseen features, or the latest release when
// everything is seen. A feature stays in it after it is marked as seen, the
// next unseen ones come in when the story ends or Latest is opened again.
const PLAYLIST_SIZE = 4
const pickPlaylist = () =>
  (unseenFeatures.value.length
    ? unseenFeatures.value
    : features.filter((feature) => feature.release === features[0].release)
  ).slice(0, PLAYLIST_SIZE)
// Shallow, so the demo components aren't made reactive.
const playlist = shallowRef(pickPlaylist())
const view = ref(0)
watch(view, (value) => {
  if (value === 0) playlist.value = pickPlaylist()
})

useHead(() => ({ title: $i18n.t('whatsNew.title') }))
</script>
