<template>
  <div
    class="whats-new-story"
    :class="{ 'whats-new-story--paused': paused }"
    :style="{ '--whats-new-story-columns': Math.min(features.length, 4) }"
  >
    <div class="whats-new-story__stage" @focusin="paused = true">
      <div class="whats-new-story__visual">
        <div class="whats-new-story__progress" aria-hidden="true">
          <span v-for="(feature, index) in features" :key="feature.id">
            <i :style="{ transform: `scaleX(${progress(index) / 100})` }"></i>
          </span>
        </div>
        <Transition name="whats-new-story__visual-">
          <component
            :is="current.demo"
            v-if="current.demo"
            :key="current.id"
            :time="time"
            aria-hidden="true"
          />
          <div
            v-else
            :key="current.id"
            class="whats-new-demo whats-new-demo--product"
            aria-hidden="true"
          >
            <Avatar
              size="x-large"
              :color="product(current).avatar"
              :icon="product(current).icon"
            />
          </div>
        </Transition>
        <button
          v-if="!reducedMotion"
          type="button"
          class="whats-new-story__pause"
          :aria-label="paused ? $t('whatsNew.play') : $t('whatsNew.pause')"
          @focusin.stop
          @click="paused = !paused"
        >
          <i :class="paused ? 'iconoir-play' : 'iconoir-pause'"></i>
        </button>
      </div>
      <div class="whats-new-story__copy">
        <Transition name="whats-new-story__text-">
          <div :key="current.id" class="whats-new-story__text">
            <div class="whats-new__meta">
              <Badge :color="product(current).badge" size="small">{{
                $t(`whatsNew.product_${current.product}`)
              }}</Badge>
              <span class="whats-new__meta-fill"></span>
              {{ current.release.version }} ·
              {{ formatDate(current.release.date, $i18n.locale) }}
            </div>
            <h2 class="whats-new-story__title">{{ $t(current.title) }}</h2>
            <p class="whats-new-story__description">
              {{ $t(current.description) }}
            </p>
            <Button
              v-if="current.docsUrl"
              tag="a"
              :href="current.docsUrl"
              target="_blank"
              rel="noopener noreferrer"
              type="secondary"
              append-icon="iconoir-arrow-right"
              >{{ $t('whatsNew.learnMore') }}</Button
            >
          </div>
        </Transition>
      </div>
    </div>
    <div class="whats-new-story__playlist">
      <button
        v-for="(feature, index) in features"
        :key="feature.id"
        type="button"
        class="whats-new-story__item"
        :class="{
          'whats-new-story__item--active': index === currentIndex,
          'whats-new-story__item--seen': seenIds.has(feature.id),
        }"
        :style="{ '--whats-new-story-index': index }"
        :aria-current="index === currentIndex ? 'true' : undefined"
        @click="select(index)"
      >
        <Avatar
          :color="product(feature).avatar"
          :icon="product(feature).icon"
        />
        <span class="whats-new-story__item-body">
          <span class="whats-new-story__item-title">{{
            $t(feature.title)
          }}</span>
          <span class="whats-new-story__item-meta"
            >{{ $t(`whatsNew.product_${feature.product}`) }} ·
            {{ feature.release.version }}</span
          >
        </span>
        <span class="whats-new-story__item-state" aria-hidden="true">
          <span class="whats-new__unread"></span>
          <i class="iconoir-check-circle-solid"></i>
        </span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  WHATS_NEW_PRODUCTS,
  formatWhatsNewDate as formatDate,
} from '@baserow/modules/core/whatsNew'

// How long each feature plays, and after how long it counts as seen.
const DURATION = 7000
const SEEN_AFTER = 2500

const props = defineProps({
  /** The features to play, as returned by `useWhatsNew`. */
  features: { type: Array, required: true },
  /** The ids of the features the user has seen. */
  seenIds: { type: Set, required: true },
})
const emit = defineEmits(['seen', 'ended'])

const product = (feature) => WHATS_NEW_PRODUCTS[feature.product]

const currentIndex = ref(0)
const elapsed = ref(0)
const paused = ref(false)
// With reduced motion every demo shows its last frame and nothing advances.
const reducedMotion = ref(false)
const current = computed(() => props.features[currentIndex.value])
const time = computed(() => (reducedMotion.value ? Infinity : elapsed.value))

function show(index) {
  currentIndex.value = index
  elapsed.value = 0
}

// Picking a feature is enough to count it as seen, also while paused. It is
// reported again, so a click retries a save that failed.
function select(index) {
  show(index)
  const feature = props.features[index]
  if (!props.seenIds.has(feature.id)) {
    reported.add(feature.id)
    emit('seen', feature.id)
  }
}

function progress(index) {
  if (index < currentIndex.value) return 100
  if (index > currentIndex.value) return 0
  return reducedMotion.value ? 100 : (elapsed.value / DURATION) * 100
}

// Each feature is reported once, so a failed save isn't retried every frame.
const reported = new Set()
function markSeen(feature) {
  if (!props.seenIds.has(feature.id) && !reported.has(feature.id)) {
    reported.add(feature.id)
    emit('seen', feature.id)
  }
}

watch(
  [current, elapsed],
  ([feature, now]) => {
    if (feature && now >= SEEN_AFTER) markSeen(feature)
  },
  { immediate: true }
)

let frame = null
let last = null
function tick(now) {
  // A background tab pauses the frames, so a long gap doesn't skip ahead.
  const delta = last === null ? 0 : Math.min(now - last, 100)
  last = now
  // With reduced motion the clock still runs to count a feature as seen, but
  // the story doesn't advance.
  if (!paused.value) {
    elapsed.value += delta
    if (!reducedMotion.value && elapsed.value >= DURATION) {
      const next = (currentIndex.value + 1) % props.features.length
      show(next)
      if (next === 0) emit('ended')
    }
  }
  frame = requestAnimationFrame(tick)
}

let motionQuery = null
function onMotionChange() {
  reducedMotion.value = motionQuery.matches
  cancelAnimationFrame(frame)
  last = null
  frame = requestAnimationFrame(tick)
}

onMounted(() => {
  motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  motionQuery.addEventListener('change', onMotionChange)
  onMotionChange()
})
onBeforeUnmount(() => {
  cancelAnimationFrame(frame)
  motionQuery.removeEventListener('change', onMotionChange)
})
</script>
