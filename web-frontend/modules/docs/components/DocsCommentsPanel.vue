<template>
  <aside
    ref="panel"
    class="docs-comments"
    :aria-label="$t('docsComments.title')"
  >
    <div class="docs-comments__head">
      <span class="docs-comments__title">{{ $t('docsComments.title') }}</span>
      <div class="docs-comments__tabs" role="tablist">
        <button
          v-for="tab in ['open', 'resolved']"
          :key="tab"
          :ref="(el) => (tabs[tab] = el)"
          type="button"
          role="tab"
          class="docs-comments__tab"
          :class="{ 'docs-comments__tab--active': shown === tab }"
          :aria-selected="shown === tab"
          @click="shown = tab"
        >
          {{ $t(`docsComments.${tab}`) }}
        </button>
      </div>
      <button
        v-tooltip="$t('docsComments.close')"
        type="button"
        class="docs-comments__close"
        :aria-label="$t('docsComments.close')"
        @click="$emit('close')"
      >
        <i class="iconoir-xmark"></i>
      </button>
    </div>
    <div ref="list" class="docs-comments__body">
      <div
        v-if="!comments.loaded.value && !comments.loadFailed.value"
        class="loading"
      ></div>
      <template v-else>
        <div
          v-if="comments.draft.value"
          class="docs-comment-thread docs-comment-thread--active"
        >
          <div class="docs-comment-thread__quote">
            {{ comments.draft.value.quote }}
          </div>
          <DocsCommentComposer
            :workspace-id="workspaceId"
            :placeholder="$t('docsComments.add')"
            autofocus
            :send="sendDraft"
            @cancel="cancelDraft"
          />
        </div>
        <DocsCommentComposer
          v-else-if="canComment && shown === 'open'"
          class="docs-comments__page-composer"
          :workspace-id="workspaceId"
          :placeholder="$t('docsComments.addOnPage')"
          :cancelable="false"
          :send="(message) => comments.createThread(message, { onPage: true })"
        />
        <DocsCommentThread
          v-for="thread in shownThreads"
          :key="thread.id"
          :thread="thread"
          :workspace-id="workspaceId"
          :active="comments.activeId.value === thread.id"
          :can-comment="canComment"
          :on-page="comments.isOnPage(thread)"
          :unsent-reply="comments.unsentReplies.get(thread.id)"
          :send-reply="(message) => comments.reply(thread, message)"
          :save-edit="
            (comment, message) => comments.editComment(comment, message)
          "
          @update-reply="comments.unsentReplies.set(thread.id, $event)"
          @select="comments.open(thread.id)"
          @resolve="
            keepFocus(thread, () => comments.setResolved(thread, $event))
          "
          @delete="keepFocus(thread, () => comments.deleteComment($event))"
        />
        <div
          v-if="!shownThreads.length && !comments.draft.value"
          class="docs-comments__empty"
        >
          {{
            shown === 'open'
              ? $t('docsComments.empty')
              : $t('docsComments.emptyResolved')
          }}
        </div>
      </template>
    </div>
  </aside>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'

import DocsCommentThread from '@baserow/modules/docs/components/DocsCommentThread'
import DocsCommentComposer from '@baserow/modules/docs/components/DocsCommentComposer'
import { hasLostFocus } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  // What `useDocsComments` returns for the page.
  comments: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  canComment: { type: Boolean, default: false },
})
defineEmits(['close'])

const panel = ref(null)
const list = ref(null)
const tabs = {}
const shown = ref('open')
const shownThreads = computed(() =>
  props.comments.sortByPosition(
    props.comments.threads.value.filter(
      (thread) => thread.resolved === (shown.value === 'resolved')
    )
  )
)

// Resolving a thread or deleting a comment removes the button that had the focus.
// It moves to the thread, the one that took its place, or the tab.
async function keepFocus(thread, change) {
  const index = shownThreads.value.indexOf(thread)
  await change()
  await focusThread(thread.id, index)
}

async function focusThread(threadId, index = -1) {
  await nextTick()
  if (!hasLostFocus() || !list.value) return
  const threads = shownThreads.value
  const next =
    threads.find((t) => t.id === threadId) ?? threads[index] ?? threads.at(-1)
  const element = next
    ? list.value.querySelector(`[data-comment-thread="${next.id}"]`)
    : tabs[shown.value]
  element?.focus()
}

async function sendDraft(message) {
  const thread = await props.comments.createThread(message)
  if (thread) focusThread(thread.id)
  return thread
}

// On narrow windows the panel lies over the page instead of next to it.
const coversPage = () => getComputedStyle(panel.value).position === 'absolute'

// Back to the text that was selected, or to the tab for who can only comment and
// when the panel hides the text, as typing would replace it unseen.
async function cancelDraft() {
  props.comments.cancelDraft()
  await nextTick()
  if (!hasLostFocus()) return
  if (coversPage() || !props.comments.focusPage()) tabs[shown.value].focus()
}

// Shows the thread opened from the page or a notification, also when it's
// resolved.
watch(
  () => props.comments.activeId.value,
  async (threadId) => {
    const thread = props.comments.threads.value.find((t) => t.id === threadId)
    if (!thread) return
    shown.value = thread.resolved ? 'resolved' : 'open'
    await nextTick()
    list.value
      ?.querySelector(`[data-comment-thread="${threadId}"]`)
      ?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }
)
</script>
