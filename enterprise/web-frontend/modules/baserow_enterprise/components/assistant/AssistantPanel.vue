<template>
  <div
    ref="panel"
    class="assistant"
    :class="{ 'assistant--editor': editorTarget || currentChat?.serviceFilter }"
  >
    <div class="assistant__header">
      <a
        v-if="editorTarget || messages.length"
        :title="$t('assistantPanel.back')"
        class="assistant__header-icon"
        @click.prevent="editorTarget ? (editorTarget = null) : clearChat()"
      >
        <i class="iconoir-nav-arrow-left"></i>
      </a>
      <div class="assistant__title">
        <i class="iconoir-sparks"></i>
        <span v-if="editorTarget || !currentChatTitle">{{
          $t('assistantPanel.title')
        }}</span>
        <span v-else>{{ currentChatTitle }}</span>
      </div>
      <div class="assistant__header-actions">
        <AssistantChatHistoryContext
          ref="chatHistory"
          :current-chat-id="editorTarget ? null : currentChatId"
          :chats="chats"
          :loading="isLoadingChats"
          @select-chat="selectAndCloseChat($event)"
        />
        <a
          ref="chatHistoryButton"
          :title="$t('assistantPanel.history')"
          class="assistant__header-icon"
          @click.prevent="toggleChatHistoryContext"
          ><i class="iconoir-clock-rotate-right"></i
        ></a>
        <div class="assistant__header-separator"></div>
        <a
          :title="$t('assistantPanel.close')"
          class="assistant__header-icon"
          @click.prevent="$bus.$emit('toggle-right-sidebar')"
          ><i class="iconoir-xmark"></i
        ></a>
      </div>
    </div>
    <div ref="scrollContainer" class="assistant__content">
      <AssistantMessageList
        v-if="showThread"
        :key="editorTarget?.id || currentChatId"
        :messages="editorTarget?.messages ?? messages"
        :running="editorTarget?.busy ?? isAssistantRunning"
      >
        <template v-if="editorTarget?.canUndo" #last-reply-actions>
          <ButtonText
            button-type="button"
            type="secondary"
            size="small"
            icon="iconoir-undo"
            @click="editorTarget.undo()"
          >
            {{ $t('kumaInlinePrompt.undo') }}
          </ButtonText>
        </template>
      </AssistantMessageList>
      <AssistantWelcomeMessage
        v-else
        :name="user.first_name"
        :ui-context="uiContext"
        :prompts="editorTarget?.suggestions ?? currentChat?.suggestions"
        @apply="editorTarget.pickSuggestion($event)"
        @prompt="$refs.message.setCurrentMessage($event)"
      />
      <ChatSuggestions
        v-if="
          editorTarget?.needsClarification &&
          !editorTarget.busy &&
          editorTarget.suggestions.length
        "
        :suggestions="editorTarget.suggestions"
        @pick="$refs.message.setCurrentMessage($event)"
      />
    </div>
    <div class="assistant__footer">
      <p
        v-if="editorTarget?.error || editorTarget?.blocked"
        role="status"
        class="kuma-inline-prompt__notice"
      >
        {{ editorTarget.error || editorTarget.blocked }}
      </p>
      <AssistantInputMessage
        ref="message"
        v-model="composerMessage"
        :context-label="editorTarget?.label"
        :maxlength="editorTarget ? 2000 : undefined"
        :disabled="Boolean(editorTarget?.busy || editorTarget?.blocked)"
        :ui-context="uiContext"
        :is-running="editorTarget?.busy ?? isAssistantRunning"
        :is-cancelling="!editorTarget && isAssistantCancelling"
        :running-message="
          editorTarget
            ? $t('kumaInlinePrompt.working')
            : assistantRunningMessage
        "
        @send-message="
          editorTarget ? editorTarget.submit($event) : handleSendMessage($event)
        "
        @cancel-message="handleCancelMessage"
      ></AssistantInputMessage>
    </div>
  </div>
</template>

<script>
import ChatSuggestions from '@baserow/modules/core/components/chat/ChatSuggestions'
import AssistantWelcomeMessage from '@baserow_enterprise/components/assistant/AssistantWelcomeMessage'
import AssistantInputMessage from '@baserow_enterprise/components/assistant/AssistantInputMessage'
import AssistantMessageList from '@baserow_enterprise/components/assistant/AssistantMessageList'
import AssistantChatHistoryContext from './AssistantChatHistoryContext'
import { mapGetters, mapActions } from 'vuex'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { provideNow } from '@baserow/modules/core/composables/useNow'
import { RUN_STATUS } from '@baserow/modules/core/chatRuns/constants'
import { SEND_OUTCOME } from '@baserow_enterprise/store/assistant'
import { navigateToAssistantLocation } from '@baserow_enterprise/utils/assistantNavigation'
import { isStopping } from '@baserow_enterprise/utils/assistant'

const WAITING_FOR_WORKER_AFTER_MS = 3000

export default {
  name: 'AssistantPanel',
  emits: ['toggle-right-sidebar'],
  components: {
    ChatSuggestions,
    AssistantWelcomeMessage,
    AssistantInputMessage,
    AssistantMessageList,
    AssistantChatHistoryContext,
  },
  props: {
    workspace: {
      type: Object,
      required: true,
    },
  },
  setup() {
    const { target, panel } = useNuxtApp().$kumaEditor
    return { now: provideNow(1000), editorTarget: target, editorPanel: panel }
  },
  data() {
    return { chatInput: '' }
  },
  computed: {
    composerMessage: {
      get() {
        return this.editorTarget?.prompt ?? this.chatInput
      },
      set(value) {
        if (this.editorTarget) this.editorTarget.prompt = value
        else this.chatInput = value
      },
    },
    ...mapGetters({
      user: 'auth/getUserObject',
      messages: 'assistant/messages',
      currentChat: 'assistant/currentChat',
      activeFollower: 'assistant/activeFollower',
      chats: 'assistant/chats',
      isLoadingChats: 'assistant/isLoadingChats',
      pendingPrompt: 'assistant/pendingPrompt',
      uiContext: 'assistant/uiContext',
      uiLocation: 'assistant/uiLocation',
    }),
    showThread() {
      if (this.editorTarget) return this.editorTarget.messages.length > 0
      return (
        this.currentChatId &&
        (this.messages.length > 0 || !this.currentChat?.serviceFilter)
      )
    },
    currentChatId() {
      return this.currentChat?.id
    },
    currentChatTitle() {
      return this.currentChat?.title
    },
    isAssistantRunning() {
      return Boolean(this.currentChat?.running || this.activeFollower)
    },
    isAssistantCancelling() {
      return isStopping(this.activeFollower, this.currentChat)
    },
    assistantRunningMessage() {
      if (this.isAssistantCancelling) {
        return this.$t('assistant.statusStopping')
      }
      const follower = this.activeFollower
      if (!follower) {
        return ''
      }
      if (follower.replayUnavailable || !follower.streaming) {
        return this.$t('assistant.statusWaitingForOutput')
      }
      // Unknown before the first catch-up, and every run queues for a moment.
      if (
        follower.cursor &&
        follower.view.status === RUN_STATUS.QUEUED &&
        this.now - follower.followedAt >= WAITING_FOR_WORKER_AFTER_MS
      ) {
        return this.$t('assistant.statusWaitingForWorker')
      }
      if (follower.view.answering) {
        return this.$t('assistant.statusAnswering')
      }
      return follower.view.progress || this.$t('assistant.statusThinking')
    },
  },
  watch: {
    editorTarget: {
      immediate: true,
      flush: 'post',
      handler(editor) {
        if (editor) this.$nextTick(() => this.$refs.message?.focus())
      },
    },
    workspace: {
      async handler(newWorkspace, previousWorkspace) {
        if (previousWorkspace?.id && previousWorkspace.id !== newWorkspace.id)
          this.editorTarget = null
        this.resetStore()
        // The selected workspace is an empty object once it goes away.
        if (newWorkspace.id === undefined) return
        await this.fetchChats(newWorkspace.id)
        // The user can have switched workspaces again while the chats loaded.
        if (this.workspace.id === newWorkspace.id) {
          await this.restoreOpenChat()
        }
      },
      immediate: true,
    },
    // Declared after the workspace watcher, so the reset above has already run
    // when a prompt is waiting for the panel to open.
    pendingPrompt: {
      handler(prompt) {
        if (prompt) {
          this.editorTarget = null
          this.sendPendingPrompt(prompt)
        }
      },
      immediate: true,
    },
    isAssistantRunning(newVal) {
      if (newVal) {
        // bring the new response into view
        this.$nextTick(() => {
          const container = this.$refs.scrollContainer
          container.scrollTop = container.scrollHeight
        })
      }
    },
    uiLocation: {
      handler(location) {
        if (!location || this.editorTarget) return
        const workspaceId = this.workspace.id
        const chatId = this.currentChatId
        // Loading may outlive this panel, chat, workspace or navigation event.
        const isCurrent = () =>
          !this.editorTarget &&
          this.$store.getters['assistant/isPanelOpen'] &&
          this.workspace.id === workspaceId &&
          this.currentChatId === chatId &&
          this.uiLocation === location
        navigateToAssistantLocation(
          this,
          workspaceId,
          location,
          isCurrent
        ).catch(notifyIf)
      },
    },
  },
  mounted() {
    this.editorPanel = this.$refs.panel
    this.setPanelOpen(true)
    const container = this.$refs.scrollContainer
    let isUserScrolling = false

    // Detect user scroll
    container.addEventListener('scroll', () => {
      const atBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight <
        30
      isUserScrolling = !atBottom
    })

    // Hidden thinking text can change without growing its capped preview.
    let previousHeight = container.scrollHeight
    const observer = new MutationObserver(() => {
      const height = container.scrollHeight
      if (height === previousHeight) return
      previousHeight = height
      if (!isUserScrolling) {
        container.scrollTop = height
      }
    })

    observer.observe(container, {
      childList: true,
      subtree: true,
    })

    // Store for cleanup
    this.scrollObserver = observer
  },

  beforeUnmount() {
    this.editorPanel = null
    this.editorTarget = null
    this.setPanelOpen(false)
    if (this.scrollObserver) {
      this.scrollObserver.disconnect()
    }
  },
  methods: {
    ...mapActions({
      sendMessage: 'assistant/sendMessage',
      cancelMessage: 'assistant/cancelMessage',
      createChat: 'assistant/createChat',
      selectChat: 'assistant/selectChat',
      clearChat: 'assistant/clearChat',
      fetchChats: 'assistant/fetchChats',
      resetStore: 'assistant/reset',
      setPendingPrompt: 'assistant/setPendingPrompt',
      setPanelOpen: 'assistant/setPanelOpen',
      restoreOpenChat: 'assistant/restoreOpenChat',
    }),

    /**
     * Sends a message that was typed somewhere else, always in a conversation of
     * its own so it doesn't continue whatever was on screen before. The running
     * answer keeps going in its own chat.
     */
    async sendPendingPrompt(prompt) {
      const workspace = this.workspace
      await this.setPendingPrompt(null)
      if (this.workspace.id !== workspace.id) return
      if (typeof prompt === 'object' && prompt.workspaceId !== workspace.id)
        return
      if (typeof prompt === 'object' && !prompt.send) {
        await this.createChat({
          serviceFilter: prompt.serviceFilter,
          suggestions: prompt.suggestions,
        })
        await this.$nextTick()
        this.$refs.message?.setCurrentMessage(prompt.draft)
        return
      }
      await this.clearChat()
      if (this.workspace.id !== workspace.id) return
      this.$refs.message?.focus()
      await this.sendOrReturnText(prompt.draft ?? prompt, workspace)
    },

    async handleSendMessage(text) {
      if (!text) return
      this.chatInput = ''
      await this.sendOrReturnText(text, this.workspace)
    },

    /**
     * Sends the text, and puts it back into the input when Kuma can't take it
     * yet, so the user doesn't have to type it again.
     */
    async sendOrReturnText(text, workspace) {
      const outcome = await this.sendMessage({ message: text, workspace })
      if ([SEND_OUTCOME.BUSY, SEND_OUTCOME.LIMIT_REACHED].includes(outcome)) {
        this.chatInput = text
        if (!this.editorTarget) this.$refs.message?.focus()
      }
    },

    async handleCancelMessage() {
      try {
        await this.cancelMessage()
      } catch (error) {
        notifyIf(error)
      }
    },

    toggleChatHistoryContext() {
      this.$refs.chatHistory.toggle(
        this.$refs.chatHistoryButton,
        'bottom',
        'left',
        10,
        4
      )
    },
    async selectAndCloseChat(chat) {
      this.editorTarget = null
      await this.selectChat(chat)
      this.$refs.chatHistory.hide()
    },
  },
}
</script>
