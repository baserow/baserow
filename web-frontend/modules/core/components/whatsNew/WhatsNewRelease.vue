<template>
  <div class="whats-new-release">
    <div class="whats-new-release__side">
      <slot name="head"></slot>
      <ul class="whats-new-release__features">
        <li
          v-for="(feature, index) in release.features"
          :key="feature.id"
          class="whats-new-release__feature"
          :class="{ 'whats-new-release__feature--active': index === current }"
        >
          <button
            type="button"
            class="whats-new-release__feature-title"
            :aria-expanded="index === current"
            @click="current = index"
          >
            <i :class="products[feature.product].icon" aria-hidden="true"></i>
            {{ $t(feature.title) }}
          </button>
          <div v-if="index === current" class="whats-new-release__feature-body">
            <p>{{ $t(feature.description) }}</p>
            <ButtonText
              v-if="feature.docsUrl"
              tag="a"
              :href="feature.docsUrl"
              target="_blank"
              rel="noopener noreferrer"
              icon="iconoir-nav-arrow-right"
              >{{ $t('whatsNew.learnMore') }}</ButtonText
            >
          </div>
        </li>
      </ul>
      <slot name="foot"></slot>
    </div>
    <div class="whats-new-release__stage">
      <Transition name="whats-new-release__stage-" mode="out-in">
        <WhatsNewDemo
          :key="release.features[current].id"
          :feature="release.features[current]"
        />
      </Transition>
      <div class="whats-new-release__arrows">
        <ButtonIcon
          type="secondary"
          icon="iconoir-nav-arrow-left"
          :disabled="current === 0"
          :title="$t('whatsNew.previous')"
          @click="current--"
        />
        <ButtonIcon
          type="secondary"
          icon="iconoir-nav-arrow-right"
          :disabled="current === release.features.length - 1"
          :title="$t('whatsNew.next')"
          @click="current++"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import WhatsNewDemo from '@baserow/modules/core/components/whatsNew/WhatsNewDemo'
import { WHATS_NEW_PRODUCTS as products } from '@baserow/modules/core/whatsNew'

defineProps({
  /** A release of `WHATS_NEW_RELEASES`. */
  release: { type: Object, required: true },
})

const current = ref(0)
</script>
