<template>
  <div class="whats-new-demo whats-new-demo--select">
    <div class="whats-new-demo__card whats-new-demo__form">
      <div class="whats-new-demo__label">
        {{ $t('whatsNewDemo.selectSearchLabel') }}
      </div>
      <div
        class="whats-new-demo__input"
        :class="{ 'whats-new-demo__input--focus': time >= 400 && !picked }"
      >
        <template v-if="picked">
          Netherlands
          <i class="whats-new-demo__check iconoir-check"></i>
        </template>
        <template v-else>
          {{ typed }}<span class="whats-new-demo__caret"></span>
        </template>
      </div>
      <div
        v-if="!picked"
        class="whats-new-demo__options whats-new-demo__pop"
        :class="{ 'whats-new-demo__pop--on': time >= 400 }"
      >
        <div
          v-for="option in options"
          :key="option"
          class="whats-new-demo__option"
          :class="{
            'whats-new-demo__option--hidden': !matches(option),
            'whats-new-demo__option--active':
              option === 'Netherlands' && time >= 2400,
          }"
        >
          {{ option }}
        </div>
      </div>
    </div>
    <WhatsNewDemoCursor
      v-if="time < 5000"
      :x="time < 2000 ? 88 : 42"
      :y="time < 2000 ? 92 : 41"
      :clicking="time >= 2800 && time < 3100"
    />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import WhatsNewDemoCursor from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoCursor'

const props = defineProps({
  /** Milliseconds since the demo started, `Infinity` shows the final frame. */
  time: { type: Number, required: true },
})

const options = [
  'Netherlands',
  'Germany',
  'Norway',
  'Nepal',
  'New Zealand',
  'Netherlands Antilles',
]

// One letter of "Neth" is typed every 400ms, starting at 700ms.
const typed = computed(() =>
  'Neth'.slice(0, Math.max(0, Math.floor((props.time - 300) / 400)))
)
const picked = computed(() => props.time >= 3000)
const matches = (option) =>
  option.toLowerCase().startsWith(typed.value.toLowerCase())
</script>
