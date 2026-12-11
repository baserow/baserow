<template>
  <div class="whats-new-demo whats-new-demo--template">
    <div
      class="whats-new-demo__card whats-new-demo__app"
      :class="{ 'whats-new-demo__app--saved': time >= 2000 }"
    >
      <div class="whats-new-demo__app-head">
        <Avatar color="blue" size="small" icon="iconoir-database" />
        Sales CRM
        <Badge
          color="green"
          size="small"
          class="whats-new-demo__pop"
          :class="{ 'whats-new-demo__pop--on': time >= 2000 }"
          >{{ $t('whatsNewDemo.templateBadge') }}</Badge
        >
      </div>
      <div class="whats-new-demo__line" style="width: 90%"></div>
      <div class="whats-new-demo__line" style="width: 70%"></div>
      <div class="whats-new-demo__line" style="width: 80%"></div>
    </div>
    <Button
      class="whats-new-demo__save"
      :class="{
        'whats-new-demo__save--pressed': time >= 1700 && time < 1950,
      }"
      size="small"
      icon="iconoir-copy"
      tabindex="-1"
      >{{ $t('whatsNewDemo.templateSave') }}</Button
    >
    <div class="whats-new-demo__installs">
      <div
        v-for="(person, index) in people"
        :key="person.name"
        class="whats-new-demo__card whats-new-demo__install"
        :class="{ 'whats-new-demo__install--on': time >= 2800 + index * 500 }"
        :style="{ '--whats-new-demo-dx': `${(1 - index) * 150}px` }"
      >
        <div class="whats-new-demo__install-head">
          <Avatar
            :color="person.color"
            size="small"
            rounded
            :initials="person.name[0]"
          />
          {{ $t('whatsNewDemo.templateWorkspace', { name: person.name }) }}
        </div>
        <Badge color="green" size="small">{{
          $t('whatsNewDemo.templateInstalled')
        }}</Badge>
      </div>
    </div>
    <WhatsNewDemoCursor
      v-if="time < 5000"
      v-bind="cursor"
      :clicking="time >= 1700 && time < 2000"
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

// Moves to the save button, clicks it and moves out of the way.
const cursor = computed(() => {
  if (props.time < 600) return { x: 88, y: 92 }
  if (props.time < 2300) return { x: 51, y: 50 }
  return { x: 92, y: 30 }
})

const people = [
  { name: 'Lisa', color: 'purple' },
  { name: 'Mo', color: 'cyan' },
  { name: 'Ana', color: 'yellow' },
]
</script>
