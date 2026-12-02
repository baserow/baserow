<template>
  <section
    class="assistant-editor"
    :class="{ 'assistant-editor--inline': inline }"
    @keyup.esc.stop="closePanel"
  >
    <div class="assistant__header">
      <div class="assistant__title">
        <i class="iconoir-sparks" aria-hidden="true"></i
        >{{
          inline
            ? (target.inlineLabels.title ?? target.title)
            : $t('assistantPanel.title')
        }}
      </div>
      <ButtonIcon
        button-type="button"
        icon="iconoir-cancel"
        size="small"
        type="secondary"
        :aria-label="$t('assistantPanel.close')"
        @click.prevent="closePanel"
      />
    </div>
    <div ref="thread" class="assistant__content">
      <div v-if="!inline && !turns.length" class="assistant-editor__welcome">
        <img :src="kuma" alt="" width="54" height="54" />
        <h2>{{ target.placeholder }}</h2>
        <ChatSuggestions
          v-if="choices.length && !disabled"
          :suggestions="choices"
          @pick="send"
        />
      </div>
      <div
        v-if="visibleTurns.length"
        class="assistant__messages-list"
        role="log"
      >
        <ChatMessage
          v-for="(turn, index) in visibleTurns"
          :key="inline ? turns.length : index"
          :own="turn.own"
        >
          <div class="chat-message__bubble">{{ turn.text }}</div>
          <template #actions>
            <ChatMessageFooter :text="turn.text" @error="copyFailed">
              <button
                v-if="
                  turn.undoDraft &&
                  !turn.undone &&
                  !busy &&
                  isEqual(target.parameters, turn.after)
                "
                class="chat-message__action assistant-editor__undo"
                type="button"
                @click="undoDraft(turn)"
              >
                <i class="iconoir-undo" aria-hidden="true"></i
                >{{ $t('kumaInlinePrompt.undo') }}
              </button>
              <span v-if="turn.undone">{{
                $t('kumaInlinePrompt.undone')
              }}</span>
              <AssistantReplyUndo
                v-if="
                  turn === turns.at(-1) &&
                  turn.actionGroupId &&
                  turn.actionGroupId === target.undoGroup.value
                "
                :group-id="turn.actionGroupId"
                :labelled="inline"
                @busy="undoing = $event"
                @done="target.undoGroup.value = null"
              />
            </ChatMessageFooter>
          </template>
        </ChatMessage>
      </div>
    </div>
    <div class="assistant__footer">
      <p v-if="notice" class="assistant-editor__notice" role="status">
        {{ notice }}
      </p>
      <p
        v-else-if="inline && busy"
        class="assistant-editor__working"
        role="status"
      >
        <span class="assistant__status-spinner" aria-hidden="true"></span>
        {{ $t('kumaInlinePrompt.working') }}
      </p>
      <textarea
        v-if="inline"
        ref="inlineInput"
        v-model="input"
        class="assistant-editor__input"
        :class="{ 'assistant-editor__input--followup': turns.length }"
        rows="2"
        maxlength="2000"
        :aria-label="target.placeholder"
        :placeholder="
          turns.length
            ? target.inlineLabels.followupPlaceholder ||
              $t('kumaInlinePrompt.revise')
            : target.placeholder
        "
        @keydown.enter="inlineEnter"
      />
      <div
        v-if="choices.length && (inline || turns.length)"
        class="assistant-editor__suggestions"
        :aria-label="$t('kumaInlinePrompt.suggestions')"
      >
        <button
          v-for="choice in choices"
          :key="choice"
          type="button"
          :disabled="disabled"
          @click="send(choice)"
        >
          {{ choice }}
        </button>
      </div>
      <div v-if="inline" class="assistant-editor__actions">
        <ButtonText
          button-type="button"
          type="secondary"
          icon="iconoir-chat-lines"
          @click="$emit('handoff')"
          >{{ $t('kumaInlinePrompt.handoff') }}</ButtonText
        >
        <Button
          button-type="button"
          size="small"
          :disabled="disabled || !input.trim()"
          @click="send(input)"
        >
          {{
            (turns.length && target.inlineLabels.followupSubmit) ||
            target.inlineLabels.submit ||
            $t('kumaPrompt.send')
          }}
        </Button>
      </div>
      <AssistantInputMessage
        v-else
        ref="composer"
        :sending="busy"
        :running-message="$t('kumaInlinePrompt.working')"
        :send-disabled="undoing || !!target.blockedMessage"
        :maxlength="2000"
        @send-message="send"
      >
        <template #context>
          <div class="assistant-editor__chip">
            <i class="iconoir-sparks" aria-hidden="true"></i>
            <span>{{ contextLabel }}</span>
            <button
              type="button"
              :aria-label="$t('kumaPrompt.detach')"
              :title="$t('kumaPrompt.detach')"
              @click="leave"
            >
              <i class="iconoir-cancel" aria-hidden="true"></i>
            </button>
          </div>
        </template>
      </AssistantInputMessage>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import cloneDeep from 'lodash/cloneDeep'
import isEqual from 'lodash/isEqual'
import { useStore } from 'vuex'
import kuma from '@baserow_enterprise/assets/images/kuma.svg?url'
import AssistantInputMessage from '@baserow_enterprise/components/assistant/AssistantInputMessage'
import AssistantService from '@baserow_enterprise/services/assistant'
import { notifyIf } from '@baserow/modules/core/utils/error'
import AssistantReplyUndo from '@baserow_enterprise/components/assistant/AssistantReplyUndo'
import ChatMessageFooter from '@baserow/modules/core/components/chat/ChatMessageFooter'
import ChatSuggestions from '@baserow/modules/core/components/chat/ChatSuggestions'
import ChatMessage from '@baserow/modules/core/components/chat/ChatMessage'

defineEmits(['handoff'])
const props = defineProps({
  inline: Boolean,
  target: { type: Object, required: true },
})
const app = useNuxtApp()
const store = useStore()
const composer = ref(null)
const thread = ref(null)
const turns = ref([...(props.target.previousTurns ?? [])])
const input = ref('')
const inlineInput = ref(null)
const visibleTurns = computed(() =>
  props.inline ? turns.value.slice(-1).filter((turn) => !turn.own) : turns.value
)
const choices = computed(() =>
  (props.target.suggestions || []).slice(0, turns.value.length ? 2 : 3)
)
const busy = ref(false)
const undoing = ref(false)
const error = ref('')
const contextLabel = computed(() =>
  [props.target.title, props.target.label].filter(Boolean).join(' · ')
)
const notice = computed(() => props.target.blockedMessage || error.value)
const disabled = computed(
  () => busy.value || undoing.value || !!props.target.blockedMessage
)
onMounted(async () => {
  await nextTick()
  if (props.inline) {
    inlineInput.value?.focus({ preventScroll: true })
  } else {
    composer.value?.focus()
  }
})
watch(
  () => props.inline,
  async (inline) => {
    if (!inline) {
      await nextTick()
      composer.value?.setCurrentMessage(input.value)
    }
  }
)
function inlineEnter(event) {
  if (!event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault()
    send(input.value)
  }
}
function undoDraft(turn) {
  if (
    !props.target.isCurrent() ||
    !isEqual(props.target.parameters, turn.after)
  )
    return
  props.target.apply(turn.undoDraft, true)
  turn.undone = true
}
function discardPendingTurn(text, message) {
  turns.value.pop()
  error.value = message
  if (props.inline) input.value ||= text
  else if (!composer.value?.currentMessage)
    composer.value?.setCurrentMessage(text)
}
onBeforeUnmount(() => {
  if (busy.value) props.target.busy(false)
})
function leave() {
  props.target.close()
  props.target.focus()
}
function closePanel() {
  leave()
  if (!props.inline) app.$bus.$emit('toggle-right-sidebar', false)
}
function copyFailed() {
  store.dispatch('toast/error', {
    title: app.$i18n.t('assistantMessageActions.copyFailed'),
  })
}
async function send(text) {
  const target = props.target
  text = text.trim()
  if (disabled.value || !target.isCurrent() || !text) return
  if (props.inline && input.value.trim() === text) input.value = ''
  const parameters = cloneDeep(target.parameters)
  busy.value = true
  target.busy(true)
  error.value = ''
  turns.value.push({ own: true, text })
  try {
    const response = await AssistantService(app.$client).runAction(
      target.action,
      text,
      parameters,
      target.workspaceId,
      target.chatUuid
    )
    if (store.getters['assistant/currentChat']?.id === target.chatUuid) {
      store.dispatch('assistant/refreshCurrentChat').catch(notifyIf)
    }
    if (!target.isCurrent()) return
    const draft = response.result?.draft
    if (draft !== undefined && !isEqual(parameters, target.parameters)) {
      discardPendingTurn(text, app.$i18n.t('kumaPrompt.draftChanged'))
      return
    }
    const undoDraft = draft !== undefined ? { draft: parameters.draft } : null
    target.apply(response.result)
    await nextTick()
    if (!target.isCurrent()) return
    const actionGroupId = response.changed ? response.actionGroupId : null
    target.undoGroup.value = actionGroupId
    const reply = response.summary
    if (reply) {
      const turn = { own: false, text: reply, actionGroupId }
      if (undoDraft && !isEqual(parameters, target.parameters)) {
        turn.undoDraft = undoDraft
        turn.after = cloneDeep(target.parameters)
      }
      turns.value.push(turn)
    }
  } catch (err) {
    if (!err.handler) throw err
    err.handler.handled()
    if (target.isCurrent()) {
      discardPendingTurn(text, err.handler.getMessage().message)
    }
  } finally {
    if (target.isCurrent()) {
      target.busy(false)
      busy.value = false
      await nextTick()
      if (thread.value) thread.value.scrollTop = thread.value.scrollHeight
    }
  }
}
</script>
