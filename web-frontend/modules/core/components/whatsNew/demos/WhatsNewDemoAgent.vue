<template>
  <div class="whats-new-demo whats-new-demo--agent">
    <div class="whats-new-demo__chat">
      <div
        class="whats-new-demo__bubble whats-new-demo__bubble--me whats-new-demo__pop"
        :class="{ 'whats-new-demo__pop--on': time >= 300 }"
      >
        {{ $t('whatsNewDemo.agentQuestion') }}
      </div>
      <div
        v-if="time < 2000"
        class="whats-new-demo__typing whats-new-demo__pop"
        :class="{ 'whats-new-demo__pop--on': time >= 900 }"
      >
        <span
          v-for="dot in 3"
          :key="dot"
          class="whats-new-demo__typing-dot"
          :style="{ '--whats-new-demo-dot': dot - 1 }"
        ></span>
      </div>
      <div
        v-else
        class="whats-new-demo__bubble whats-new-demo__bubble--bot whats-new-demo__pop whats-new-demo__pop--on"
      >
        {{ $t('whatsNewDemo.agentAnswer') }}
      </div>
      <div
        class="whats-new-demo__bubble whats-new-demo__bubble--me whats-new-demo__pop"
        :class="{ 'whats-new-demo__pop--on': time >= 3000 }"
      >
        {{ $t('whatsNewDemo.agentTask') }}
      </div>
    </div>
    <div
      class="whats-new-demo__card whats-new-demo__rows whats-new-demo__pop"
      :class="{ 'whats-new-demo__pop--on': time >= 3900 }"
    >
      <div
        v-for="(deal, index) in deals"
        :key="deal.name"
        class="whats-new-demo__row"
      >
        <b>{{ deal.name }}</b>
        <span class="whats-new-demo__muted">{{ deal.value }}</span>
        <span>{{ deal.owner }}</span>
        <Badge
          color="green"
          size="small"
          class="whats-new-demo__pop"
          :class="{ 'whats-new-demo__pop--on': time >= 4500 + index * 400 }"
          >{{ $t('whatsNewDemo.agentReminderSet') }}</Badge
        >
      </div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  /** Milliseconds since the demo started, `Infinity` shows the final frame. */
  time: { type: Number, required: true },
})

const deals = [
  { name: 'Northwind renewal', value: '€24,000', owner: 'Sara' },
  { name: 'Stark onboarding', value: '€44,000', owner: 'Tom' },
  { name: 'Tyrell research', value: '€88,400', owner: 'Tom' },
]
</script>
