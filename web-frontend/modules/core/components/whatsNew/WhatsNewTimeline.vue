<template>
  <div class="whats-new-timeline">
    <div class="whats-new-timeline__filters">
      <Chips
        v-for="filter in filters"
        :key="filter"
        size="small"
        :active="filter === product"
        :aria-pressed="filter === product"
        @click="product = filter"
        >{{ $t(`whatsNew.product_${filter}`) }}</Chips
      >
    </div>
    <div
      v-for="(release, releaseIndex) in visibleReleases"
      :key="release.version"
      class="whats-new-timeline__release"
      :class="{
        'whats-new-timeline__release--installed':
          release.version === installedVersion,
      }"
      :style="{ '--whats-new-timeline-index': releaseIndex }"
    >
      <span class="whats-new-timeline__dot" aria-hidden="true"></span>
      <div class="whats-new-timeline__head">
        <Badge rounded size="small">{{ release.version }}</Badge>
        <span class="whats-new__meta">
          {{ formatDate(release.date, $i18n.locale) }}
          <template v-if="release.version === installedVersion">
            · {{ $t('whatsNew.installed') }}
          </template>
        </span>
      </div>
      <div
        v-for="feature in release.features"
        :key="feature.id"
        class="whats-new-timeline__item"
        :class="{ 'whats-new-timeline__item--compact': !feature.demo }"
      >
        <div
          v-if="feature.demo"
          class="whats-new-timeline__visual"
          aria-hidden="true"
        >
          <component :is="feature.demo" :time="Infinity" />
        </div>
        <div>
          <Badge :color="products[feature.product].badge" size="small">{{
            $t(`whatsNew.product_${feature.product}`)
          }}</Badge>
          <h3 class="whats-new-timeline__title">{{ $t(feature.title) }}</h3>
          <p class="whats-new-timeline__description">
            {{ $t(feature.description) }}
          </p>
          <ButtonText
            v-if="feature.docsUrl"
            tag="a"
            :href="feature.docsUrl"
            target="_blank"
            rel="noopener noreferrer"
            icon="iconoir-arrow-right"
            >{{ $t('whatsNew.learnMore') }}</ButtonText
          >
        </div>
      </div>
      <a
        class="whats-new-timeline__fixes"
        :href="changelogUrl"
        target="_blank"
        rel="noopener noreferrer"
      >
        <i class="iconoir-nav-arrow-right"></i>
        {{ $t('whatsNew.fixes', { count: release.fixes }) }}
      </a>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useNuxtApp } from '#app'
import {
  WHATS_NEW_CHANGELOG_URL as changelogUrl,
  WHATS_NEW_PRODUCTS as products,
  WHATS_NEW_RELEASES,
  formatWhatsNewDate as formatDate,
} from '@baserow/modules/core/whatsNew'

const installedVersion = useNuxtApp().$baserowVersion

const filters = [
  'all',
  ...new Set(
    WHATS_NEW_RELEASES.flatMap((release) =>
      release.features.map((feature) => feature.product)
    )
  ),
]
const product = ref('all')

const visibleReleases = computed(() =>
  WHATS_NEW_RELEASES.map((release) => ({
    ...release,
    features: release.features.filter(
      (feature) => product.value === 'all' || feature.product === product.value
    ),
  })).filter((release) => release.features.length)
)
</script>
