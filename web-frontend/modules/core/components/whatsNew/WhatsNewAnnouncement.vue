<template>
  <div>
    <Transition name="whats-new-card-">
      <WhatsNewCard
        v-if="announce && !release.major"
        class="whats-new-announcement"
        :release="release"
        :can-open="!!workspaceId"
        @close="closeCard()"
        @open="openPage()"
      />
    </Transition>
    <Modal
      v-if="release.major"
      ref="modal"
      class="whats-new-modal"
      :box-padding="false"
      :close-button="false"
      role="dialog"
      aria-modal="true"
      aria-labelledby="whats-new-modal-title"
      @show="focusGotIt()"
      @hidden="markLatestSeen()"
    >
      <WhatsNewRelease :release="release">
        <template #head>
          <h2 id="whats-new-modal-title" class="whats-new-modal__title">
            {{ $t('whatsNew.inBaserow', { version: release.version }) }}
          </h2>
        </template>
        <template #foot>
          <div class="whats-new-modal__foot">
            <Button v-if="workspaceId" type="secondary" @click="openPage()">{{
              $t('whatsNew.seeAllReleases')
            }}</Button>
            <Button ref="gotIt" @click="modal.hide()">{{
              $t('whatsNew.gotIt')
            }}</Button>
          </div>
        </template>
      </WhatsNewRelease>
      <button
        type="button"
        class="whats-new__close whats-new-modal__close"
        :title="$t('whatsNew.close')"
        @click="modal.hide()"
      >
        <i class="iconoir-xmark" aria-hidden="true"></i>
      </button>
    </Modal>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useStore } from 'vuex'
import { useNuxtApp, useRoute, useRouter } from '#imports'

import WhatsNewCard from '@baserow/modules/core/components/whatsNew/WhatsNewCard'
import WhatsNewRelease from '@baserow/modules/core/components/whatsNew/WhatsNewRelease'
import { useWhatsNew } from '@baserow/modules/core/composables/useWhatsNew'

// Lets the page settle before the announcement shows up.
const DELAY = 1500

const store = useStore()
const route = useRoute()
const router = useRouter()
const { $registry } = useNuxtApp()
const { latestRelease: release, hasUnseen, markLatestSeen } = useWhatsNew()

const modal = ref(null)
const gotIt = ref(null)
const ready = ref(false)

const workspaceId = computed(
  () =>
    store.getters['workspace/getSelected']?.id ??
    store.getters['workspace/getAll'][0]?.id
)

// A guided tour, like the welcome tour of a new user, goes first.
const guidedTourActive = computed(() => {
  const completed = store.getters['auth/getCompletedGuidedTour']
  return (
    store.getters['guidedTour/isForced'] ||
    Object.values($registry.getAll('guidedTour')).some(
      (tour) => !completed.includes(tour.getType()) && tour.isActive(route)
    )
  )
})

const announce = computed(
  () =>
    ready.value &&
    hasUnseen.value &&
    route.name !== 'whats-new' &&
    !guidedTourActive.value
)

// The modal stays open once shown, also when the conditions change.
watch(announce, (value) => {
  if (value && release.major && !modal.value.isOpen()) modal.value.show()
})

let timeout = null
onMounted(() => {
  timeout = setTimeout(() => (ready.value = true), DELAY)
})
onBeforeUnmount(() => clearTimeout(timeout))

async function focusGotIt() {
  await nextTick()
  gotIt.value?.$el.focus()
}

// The card isn't modal, so focus moves to the menu that leads back to it.
function closeCard() {
  markLatestSeen()
  document.querySelector('.sidebar__account-trigger')?.focus()
}

function openPage() {
  markLatestSeen()
  modal.value?.hide(false)
  if (!workspaceId.value) return
  router.push({
    name: 'whats-new',
    params: { workspaceId: workspaceId.value },
  })
}
</script>
