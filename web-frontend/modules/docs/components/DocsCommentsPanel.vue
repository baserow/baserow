<template>
  <aside class="docs-comments" :aria-label="$t('docsComments.title')">
    <div class="docs-comments__head">
      <span class="docs-comments__title">{{ $t('docsComments.title') }}</span>
      <div class="docs-comments__tabs" role="tablist">
        <button
          v-for="tab in ['open', 'resolved']"
          :key="tab"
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
            :send="(message) => comments.createThread(message)"
            @cancel="comments.cancelDraft()"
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
          :send-reply="(message) => comments.reply(thread, message)"
          :save-edit="
            (comment, message) => comments.editComment(comment, message)
          "
          @select="comments.open(thread.id)"
          @resolve="comments.setResolved(thread, $event)"
          @delete="comments.deleteComment(thread, $event)"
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

const props = defineProps({
  // What `useDocsComments` returns for the page.
  comments: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  canComment: { type: Boolean, default: false },
})
defineEmits(['close'])

const list = ref(null)
const shown = ref('open')
const shownThreads = computed(() =>
  props.comments.sortByPosition(
    props.comments.threads.value.filter(
      (thread) => thread.resolved === (shown.value === 'resolved')
    )
  )
)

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
