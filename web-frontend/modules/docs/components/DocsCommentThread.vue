<template>
  <div
    ref="root"
    class="docs-comment-thread"
    :class="{
      'docs-comment-thread--active': active,
      'docs-comment-thread--resolved': thread.resolved,
    }"
    :data-comment-thread="thread.id"
    tabindex="-1"
    @click="$emit('select')"
  >
    <div class="docs-comment-thread__head">
      <div
        v-if="thread.quote"
        class="docs-comment-thread__quote"
        :class="{ 'docs-comment-thread__quote--deleted': !onPage }"
      >
        {{ thread.quote }}
      </div>
      <div v-else class="docs-comment-thread__page">
        {{ $t('docsComments.onPage') }}
      </div>
      <button
        v-if="canComment"
        v-tooltip="
          thread.resolved
            ? $t('docsComments.reopen')
            : $t('docsComments.resolve')
        "
        type="button"
        class="docs-comment-thread__resolve"
        :aria-label="
          thread.resolved
            ? $t('docsComments.reopen')
            : $t('docsComments.resolve')
        "
        @click.stop="$emit('resolve', !thread.resolved)"
      >
        <i
          :class="thread.resolved ? 'iconoir-undo' : 'iconoir-check-circle'"
        ></i>
      </button>
    </div>
    <div v-if="thread.quote && !onPage" class="docs-comment-thread__note">
      {{ $t('docsComments.textDeleted') }}
    </div>
    <div v-if="thread.resolved" class="docs-comment-thread__note">
      {{
        thread.resolved_by
          ? $t('docsComments.resolvedBy', {
              name: thread.resolved_by.first_name,
            })
          : $t('docsComments.resolved')
      }}
    </div>
    <DocsComment
      v-for="comment in shownComments"
      :key="comment.id"
      :comment="comment"
      :workspace-id="workspaceId"
      :can-edit="canComment"
      :can-delete="canComment"
      :save-edit="(message) => saveEdit(comment, message)"
      @delete="$emit('delete', comment)"
    />
    <button
      v-if="hiddenCount"
      type="button"
      class="docs-comment-thread__more"
      @click.stop="showAll"
    >
      {{ $t('docsComments.moreReplies', { count: hiddenCount }, hiddenCount) }}
    </button>
    <button
      v-if="!active && canComment && !thread.resolved"
      type="button"
      class="docs-comment-thread__more"
      @click.stop="startReply"
    >
      {{ $t('docsComments.replyButton') }}
    </button>
    <DocsCommentComposer
      v-if="active && canComment && !thread.resolved"
      ref="composer"
      :workspace-id="workspaceId"
      :placeholder="$t('docsComments.reply')"
      :cancelable="false"
      :initial-message="unsentReply"
      :send="sendReply"
      @update="$emit('update-reply', $event)"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'

import DocsComment from '@baserow/modules/docs/components/DocsComment'
import DocsCommentComposer from '@baserow/modules/docs/components/DocsCommentComposer'
import { hasLostFocus } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  thread: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  active: { type: Boolean, default: false },
  canComment: { type: Boolean, default: false },
  // Whether the commented text is still in the page.
  onPage: { type: Boolean, default: true },
  // The reply that was written here before but not sent.
  unsentReply: { type: Object, default: null },
  // Save a reply and an edited comment; each resolves to whether it saved.
  sendReply: { type: Function, required: true },
  saveEdit: { type: Function, required: true },
})
const emit = defineEmits(['select', 'resolve', 'delete', 'update-reply'])

const root = ref(null)
const composer = ref(null)

// Opens the thread with the cursor in its reply box.
async function startReply() {
  emit('select')
  await nextTick()
  composer.value?.focus()
}

// The button goes once every comment shows.
async function showAll() {
  emit('select')
  await nextTick()
  if (hasLostFocus()) root.value?.focus()
}

// A closed thread shows its first and last comments, like Notion.
const shownComments = computed(() => {
  const { comments } = props.thread
  if (props.active || comments.length <= 2) return comments
  return [comments[0], comments[comments.length - 1]]
})
const hiddenCount = computed(
  () => props.thread.comments.length - shownComments.value.length
)
</script>
