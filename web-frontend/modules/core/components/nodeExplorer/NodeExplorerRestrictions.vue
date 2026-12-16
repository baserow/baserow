<template>
  <div class="node-explorer-restrictions">
    <div class="node-explorer-restrictions__header">
      <button
        ref="back"
        type="button"
        class="node-explorer-restrictions__back"
        :aria-label="$t('action.back')"
        @click.stop="$emit('back')"
      >
        <i class="iconoir-nav-arrow-left" aria-hidden="true" />
      </button>
      <div>
        <strong>{{ $t('nodeExplorer.unavailable') }}</strong>
        <div v-if="location" class="node-explorer-restrictions__location">
          {{ location }}
        </div>
      </div>
    </div>
    <div class="node-explorer-restrictions__groups">
      <div v-for="group in groups" :key="group.key">
        <div class="node-explorer-restrictions__heading">
          <button
            type="button"
            class="node-explorer-restrictions__toggle"
            :aria-expanded="expanded.has(group.key)"
            @click="toggle(group.key)"
          >
            <i
              :class="
                expanded.has(group.key)
                  ? 'iconoir-nav-arrow-down'
                  : 'iconoir-nav-arrow-right'
              "
              aria-hidden="true"
            />
            {{ group.providerName }} ({{ group.items.length }})
          </button>
          <span
            v-tooltip:[tooltipOptions]="group.explanation"
            tabindex="0"
            class="node-explorer-restrictions__tag"
            :aria-label="group.explanation"
            >{{ group.tag }}</span
          >
        </div>
        <template v-if="expanded.has(group.key)">
          <div
            v-for="item in group.items"
            :key="item.key"
            class="node-explorer-restrictions__item"
          >
            <i class="iconoir-lock" aria-hidden="true" />
            {{ item.name }}
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
const props = defineProps({
  items: { type: Array, required: true },
  location: { type: String, default: '' },
})
defineEmits(['back'])

const back = ref(null)
const tooltipOptions = { showOnFocus: true }
const groups = computed(() => {
  const result = new Map()
  for (const item of props.items) {
    const { groupKey, tag, explanation, providerName } = item
    if (!result.has(groupKey)) {
      result.set(groupKey, {
        key: groupKey,
        providerName,
        tag,
        explanation,
        items: [],
      })
    }
    result.get(groupKey).items.push(item)
  }
  return [...result.values()]
})
const expanded = reactive(new Set([groups.value[0].key]))

function toggle(key) {
  if (expanded.has(key)) {
    expanded.delete(key)
  } else {
    expanded.add(key)
  }
}

onMounted(() => back.value.focus())
</script>
