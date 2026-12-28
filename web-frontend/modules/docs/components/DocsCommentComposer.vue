<template>
  <div class="docs-comment-composer" @keydown.esc.stop="$emit('cancel')">
    <RichTextEditor
      ref="input"
      v-model="message"
      class="docs-comment-composer__input"
      :mentionable-users="members"
      :placeholder="placeholder"
      :enter-stop-edit="true"
      @stop-edit="submit"
    />
    <div class="docs-comment-composer__actions">
      <Button
        v-if="cancelable"
        type="secondary"
        size="small"
        @click="$emit('cancel')"
      >
        {{ $t('action.cancel') }}
      </Button>
      <Button
        type="primary"
        size="small"
        :disabled="empty"
        :loading="sending"
        @click="submit"
      >
        {{ submitLabel || $t('docsComments.send') }}
      </Button>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch, watchEffect } from 'vue'
import { useNuxtApp } from '#imports'

import { clone } from '@baserow/modules/core/utils/object'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor.vue'
import { hasLostFocus } from '@baserow/modules/docs/utils/blocks'
import { isEmptyMessage } from '@baserow/modules/docs/utils/comments'

const props = defineProps({
  workspaceId: { type: Number, required: true },
  // Saves the message; resolves to whether it was saved. The text stays
  // until then, so a refused comment isn't lost.
  send: { type: Function, required: true },
  placeholder: { type: String, default: null },
  submitLabel: { type: String, default: null },
  // The comment being edited, or a reply that wasn't sent yet.
  initialMessage: { type: Object, default: null },
  autofocus: { type: Boolean, default: false },
  cancelable: { type: Boolean, default: true },
})
const emit = defineEmits(['cancel', 'update'])

const { $store, $i18n } = useNuxtApp()
const input = ref(null)
// Screen readers don't read the placeholder, so the box is named after it.
watchEffect(() => {
  const label =
    props.placeholder?.replace(/…$/, '') ?? $i18n.t('docsComments.edit')
  input.value?.editor?.view.dom.setAttribute('aria-label', label)
})
const message = ref(props.initialMessage ? clone(props.initialMessage) : '')
watch(message, (value) => emit('update', value || null))
const empty = computed(() => isEmptyMessage(message.value))
const members = computed(
  () => $store.getters['workspace/getCollaborators'](props.workspaceId) ?? []
)

const sending = ref(false)

async function submit() {
  if (empty.value || sending.value) return
  sending.value = true
  try {
    if (await props.send(message.value)) message.value = ''
  } finally {
    sending.value = false
  }
  // The button is disabled while sending, which drops its focus.
  await nextTick()
  if (hasLostFocus()) focus()
}

function focus() {
  input.value?.focus()
}

onMounted(async () => {
  if (props.autofocus) {
    await nextTick()
    focus()
  }
})

defineExpose({ focus })
</script>
