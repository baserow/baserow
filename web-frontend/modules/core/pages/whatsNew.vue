<template>
  <div class="layout__col-2-scroll layout__col-2-scroll--white-background">
    <div class="whats-new">
      <div class="whats-new__head">
        <h1 class="whats-new__title">{{ $t('whatsNew.title') }}</h1>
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

      <template v-if="view === 0">
        <div class="whats-new__release">
          <WhatsNewRelease :release="latestRelease">
            <template #head>
              <div class="whats-new__date">
                {{ formatDate(latestRelease.date, $i18n.locale) }}
              </div>
              <h2 class="whats-new__release-title">
                {{ $t('whatsNew.baserow', { version: latestRelease.version }) }}
              </h2>
            </template>
          </WhatsNewRelease>
        </div>
        <template v-if="latestRelease.also?.length">
          <h2 class="whats-new__subtitle">
            {{ $t('whatsNew.alsoIn', { version: latestRelease.version }) }}
          </h2>
          <WhatsNewList :items="latestRelease.also" />
        </template>
        <a
          class="whats-new__fixes"
          :href="changelogUrl"
          target="_blank"
          rel="noopener noreferrer"
        >
          <i class="iconoir-nav-arrow-right" aria-hidden="true"></i>
          {{ $t('whatsNew.fixes', { count: latestRelease.fixes }) }}
        </a>
      </template>

      <template v-else>
        <div class="whats-new__filters">
          <Chips
            v-for="filter in filters"
            :key="filter"
            size="small"
            :icon="filter === 'all' ? null : products[filter].icon"
            :active="filter === product"
            :aria-pressed="filter === product"
            @click="product = filter"
            >{{ $t(`whatsNew.product_${filter}`) }}</Chips
          >
        </div>
        <section
          v-for="release in visibleReleases"
          :key="release.version"
          class="whats-new__timeline-release"
        >
          <div class="whats-new__timeline-head">
            <h2 class="whats-new__release-title">
              {{ $t('whatsNew.baserow', { version: release.version }) }}
            </h2>
            <span class="whats-new__date">
              {{ formatDate(release.date, $i18n.locale) }}
              <template v-if="release.version === $baserowVersion">
                · {{ $t('whatsNew.installed') }}
              </template>
            </span>
          </div>
          <WhatsNewList :items="release.items" />
          <a
            class="whats-new__fixes"
            :href="changelogUrl"
            target="_blank"
            rel="noopener noreferrer"
          >
            <i class="iconoir-nav-arrow-right" aria-hidden="true"></i>
            {{ $t('whatsNew.fixes', { count: release.fixes }) }}
          </a>
        </section>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { createError, useNuxtApp, useRoute } from '#app'
import { useHead } from '#imports'

import { StoreItemLookupError } from '@baserow/modules/core/errors'
import WhatsNewList from '@baserow/modules/core/components/whatsNew/WhatsNewList'
import WhatsNewRelease from '@baserow/modules/core/components/whatsNew/WhatsNewRelease'
import { useWhatsNew } from '@baserow/modules/core/composables/useWhatsNew'
import {
  WHATS_NEW_CHANGELOG_URL as changelogUrl,
  WHATS_NEW_PRODUCTS as products,
  WHATS_NEW_RELEASES,
  formatWhatsNewDate as formatDate,
} from '@baserow/modules/core/whatsNew'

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

const { latestRelease, markLatestSeen } = useWhatsNew()
// Opening the page shows the newest release, so it no longer needs announcing.
onMounted(markLatestSeen)

const view = ref(0)

const filters = [
  'all',
  ...new Set(
    WHATS_NEW_RELEASES.flatMap((release) =>
      [...release.features, ...(release.also ?? [])].map((item) => item.product)
    )
  ),
]
const product = ref('all')

const visibleReleases = computed(() =>
  WHATS_NEW_RELEASES.map((release) => ({
    ...release,
    items: [...release.features, ...(release.also ?? [])].filter(
      (item) => product.value === 'all' || item.product === product.value
    ),
  })).filter((release) => release.items.length)
)

useHead(() => ({ title: $i18n.t('whatsNew.title') }))
</script>
