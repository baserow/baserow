<template>
  <div v-if="users.length" class="docs-page-presence">
    <PresenceBadge
      v-for="user in visibleUsers"
      :key="user.userId"
      :user-id="user.userId"
      :presence-id="user.presenceId"
    />
    <div
      v-if="hiddenUsers.length"
      v-tooltip="hiddenUsers.map((user) => user.name).join(', ')"
      class="avatar avatar--medium avatar--rounded presence-bar__overflow"
    >
      +{{ hiddenUsers.length }}
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useNuxtApp } from '#imports'

import PresenceBadge from '@baserow/modules/core/components/presence/PresenceBadge'
import { getPresenceVisibleUsers } from '@baserow/modules/database/utils/presence'

const props = defineProps({
  // The others on the page, as `useDocsPresence` returns them.
  others: { type: Array, required: true },
})

const maxVisible = getPresenceVisibleUsers(useNuxtApp())
// One avatar per person, even with the page open in several tabs, in the order
// of the presence bar of a table, so everyone sees the same ones.
const users = computed(() =>
  [
    ...new Map(props.others.map((other) => [other.userId, other])).values(),
  ].sort((a, b) => a.userId - b.userId)
)
const visibleUsers = computed(() => users.value.slice(0, maxVisible))
const hiddenUsers = computed(() => users.value.slice(maxVisible))
</script>
