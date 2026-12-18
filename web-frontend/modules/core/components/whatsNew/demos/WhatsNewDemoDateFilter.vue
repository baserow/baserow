<template>
  <div class="whats-new-demo whats-new-demo--date">
    <div class="whats-new-demo__filter">
      {{ $t('whatsNewDemo.dateFilterLabel') }}
      <Badge v-if="time < 1800" size="small">{{
        $t('whatsNewDemo.dateFilterAnyTime')
      }}</Badge>
      <Badge v-else color="yellow" size="small">{{
        $t('whatsNewDemo.dateFilterRange')
      }}</Badge>
    </div>
    <div class="whats-new-demo__card whats-new-demo__calendar">
      <div class="whats-new-demo__calendar-head">
        {{ $t('whatsNewDemo.dateFilterMonth') }}
      </div>
      <div class="whats-new-demo__days">
        <span
          v-for="day in 28"
          :key="day"
          :class="{
            'whats-new-demo__day--on': isPicked(day),
            'whats-new-demo__day--edge': isPicked(day) && [8, 12].includes(day),
          }"
          >{{ day }}</span
        >
      </div>
    </div>
    <div class="whats-new-demo__card whats-new-demo__chart">
      <div class="whats-new-demo__muted">
        {{ $t('whatsNewDemo.dateFilterChart') }}
      </div>
      <div class="whats-new-demo__total">
        <Transition name="whats-new-demo__swap">
          <span :key="time >= 1900">{{
            time >= 1900 ? '€156k' : '€612k'
          }}</span>
        </Transition>
      </div>
      <div class="whats-new-demo__bars">
        <div
          v-for="(bar, index) in bars"
          :key="index"
          class="whats-new-demo__bar"
          :class="{
            'whats-new-demo__bar--on': time >= 1900 + index * 80,
          }"
          :style="{ height: `${time >= 1900 + index * 80 ? bar[1] : bar[0]}%` }"
        ></div>
      </div>
    </div>
  </div>
</template>

<script setup>
const props = defineProps({
  /** Milliseconds since the demo started, `Infinity` shows the final frame. */
  time: { type: Number, required: true },
})

// Bar heights in percent, before and after the range is picked.
const bars = [
  [55, 20],
  [80, 70],
  [40, 90],
  [95, 35],
  [60, 50],
  [70, 25],
]

// The days from the 8th to the 12th are picked one after the other.
const isPicked = (day) =>
  day >= 8 && day <= 12 && props.time >= 900 + (day - 8) * 160
</script>
