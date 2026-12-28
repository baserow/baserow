<template>
  <section
    class="whats-new-card"
    role="dialog"
    aria-labelledby="whats-new-card-title"
    @keydown.esc="$emit('close')"
  >
    <div class="whats-new-card__head">
      <h2 id="whats-new-card-title" class="whats-new-card__title">
        {{ $t('whatsNew.inVersion', { version: release.version }) }}
      </h2>
      <button
        type="button"
        class="whats-new__close"
        :title="$t('whatsNew.close')"
        @click="$emit('close')"
      >
        <i class="iconoir-xmark" aria-hidden="true"></i>
      </button>
    </div>
    <div class="whats-new-card__stage">
      <Transition name="whats-new-release__stage-" mode="out-in">
        <WhatsNewDemo :key="feature.id" :feature="feature" />
      </Transition>
    </div>
    <div class="whats-new-card__body">
      <div class="whats-new-card__steps" aria-hidden="true">
        <span
          v-for="(item, index) in release.features"
          :key="item.id"
          :class="{ 'whats-new-card__step--active': index === current }"
        ></span>
      </div>
      <h3 class="whats-new-card__feature">{{ $t(feature.title) }}</h3>
      <p class="whats-new-card__description">
        {{ $t(feature.description) }}
      </p>
      <div class="whats-new-card__foot">
        <Button v-if="canOpen" type="secondary" @click="$emit('open')">{{
          $t('whatsNew.seeWhatsNew')
        }}</Button>
        <div class="whats-new-card__arrows">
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
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import WhatsNewDemo from '@baserow/modules/core/components/whatsNew/WhatsNewDemo'

const props = defineProps({
  /** A release of `WHATS_NEW_RELEASES`. */
  release: { type: Object, required: true },
  /** Whether the What's new page can be opened. */
  canOpen: { type: Boolean, default: true },
})
defineEmits(['close', 'open'])

const current = ref(0)
const feature = computed(() => props.release.features[current.value])
</script>
