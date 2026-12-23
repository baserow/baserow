<template>
  <div
    class="docs-comment-item"
    :class="{ 'docs-comment-item--editing': editing }"
  >
    <div class="docs-comment-item__head">
      <div
        class="avatar avatar--small avatar--rounded avatar--blue docs-comment-item__avatar"
      >
        {{ $filters.nameAbbreviation(name) }}
      </div>
      <span class="docs-comment-item__name">{{ name }}</span>
      <span v-tooltip="exactTime" class="docs-comment-item__time">
        {{ relativeTime }}
        <template v-if="comment.edited">
          {{ $t('docsComments.edited') }}
        </template>
      </span>
      <span v-if="own && !editing" class="docs-comment-item__actions">
        <button
          v-if="canEdit"
          ref="editButton"
          v-tooltip="$t('docsComments.edit')"
          type="button"
          class="docs-comment-item__action"
          :aria-label="$t('docsComments.edit')"
          @click.stop="startEdit"
        >
          <i class="iconoir-edit-pencil"></i>
        </button>
        <button
          v-if="canDelete"
          v-tooltip="$t('docsComments.delete')"
          type="button"
          class="docs-comment-item__action"
          :aria-label="$t('docsComments.delete')"
          @click.stop="$emit('delete')"
        >
          <i class="iconoir-bin"></i>
        </button>
      </span>
    </div>
    <DocsCommentComposer
      v-if="editing"
      :initial-message="comment.message"
      :workspace-id="workspaceId"
      :submit-label="$t('docsComments.save')"
      autofocus
      :send="save"
      @cancel="stopEdit"
    />
    <RichTextEditor
      v-else
      ref="text"
      :key="messageKey"
      class="docs-comment-item__message"
      :model-value="comment.message"
      :editable="false"
      :mentionable-users="members"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watchEffect } from 'vue'
import { useNuxtApp } from '#imports'

import moment from '@baserow/modules/core/moment'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor.vue'
import DocsCommentComposer from '@baserow/modules/docs/components/DocsCommentComposer'
import { hasLostFocus } from '@baserow/modules/docs/utils/blocks'

const props = defineProps({
  comment: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  canEdit: { type: Boolean, default: false },
  canDelete: { type: Boolean, default: false },
  // Saves an edited message; resolves to whether it was saved.
  saveEdit: { type: Function, default: async () => false },
})
defineEmits(['delete'])

const { $store, $i18n } = useNuxtApp()
const editing = ref(false)
const editButton = ref(null)
const text = ref(null)
// The editor calls itself a text box, but this one can't be typed in.
watchEffect(() => {
  text.value?.editor?.view.dom.setAttribute('role', 'none')
})
const own = computed(
  () => props.comment.user?.id === $store.getters['auth/getUserId']
)
const name = computed(
  () => props.comment.user?.first_name ?? $i18n.t('docsComments.deletedUser')
)
const members = computed(
  () => $store.getters['workspace/getCollaborators'](props.workspaceId) ?? []
)
const created = computed(() =>
  moment.utc(props.comment.created_on).tz(moment.tz.guess())
)
const relativeTime = computed(() => created.value.fromNow())
const exactTime = computed(() => created.value.format('L LT'))
// The read-only editor shows its first content only, so an edit by someone
// else renders a new one.
const messageKey = computed(() => JSON.stringify(props.comment.message))

function startEdit() {
  editing.value = true
}

async function stopEdit() {
  editing.value = false
  await nextTick()
  if (hasLostFocus()) editButton.value?.focus()
}

async function save(message) {
  const saved = await props.saveEdit(message)
  if (saved) stopEdit()
  return saved
}
</script>
