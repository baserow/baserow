import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useStore } from 'vuex'
import { useNuxtApp } from '#app'
import { uuid } from '@baserow/modules/core/utils/string'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { ResponseErrorMessage } from '@baserow/modules/core/plugins/clientHandler'
import ApplicationService from '@baserow/modules/core/services/application'
import {
  isTerminalStatus,
  STEP_STATUS,
} from '@baserow/modules/core/chatRuns/constants'
import { AGENT_RUN_TYPE } from '@baserow/modules/agent/chatRunTypes'
import AgentApplicationService from '@baserow/modules/agent/services/agentApplication'
import { API_ERROR_CODE } from '@baserow/modules/agent/constants'
import { managesConversation } from '@baserow/modules/agent/utils/conversations'
import {
  AGENT_REPLY_STATUS,
  APPROVAL_STATUS,
  pendingApprovals,
} from '@baserow/modules/agent/utils/replies'

// The API's order, so positions compare with the pages it returns.
const byNewest = (a, b) =>
  Date.parse(b.updated_on) - Date.parse(a.updated_on) || b.id - a.id
const byListPosition = (a, b) =>
  Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)) || byNewest(a, b)
const pick = (source, fields) =>
  Object.fromEntries(fields.map((field) => [field, source[field]]))

/** Approval snapshots are complete: rows are only added and decisions are final. */
function isOlderApprovalSnapshot(current, incoming) {
  if (!current.approvals?.length) return false
  const incomingApprovals = new Map(
    (incoming.approvals || []).map((approval) => [approval.id, approval])
  )
  return current.approvals.some((approval) => {
    const next = incomingApprovals.get(approval.id)
    return (
      !next ||
      (approval.status !== APPROVAL_STATUS.PENDING &&
        next.status !== approval.status)
    )
  })
}

/** Merge pages given oldest first in place, never undoing a reply's end. */
export function mergeMessages(...pages) {
  const merged = new Map()
  for (const message of pages.flat()) {
    const current = merged.get(message.uuid)
    if (!current) {
      merged.set(message.uuid, message)
    } else if (
      (!isTerminalStatus(current.status) || isTerminalStatus(message.status)) &&
      !isOlderApprovalSnapshot(current, message)
    ) {
      Object.assign(current, message)
    }
  }
  // IDs are the API's chronological order, including equal/imported timestamps.
  return [...merged.values()].sort((a, b) =>
    a.id != null && b.id != null ? a.id - b.id : 0
  )
}

const REJECTED_MESSAGE_ERRORS = [
  API_ERROR_CODE.AGENT_NOT_READY,
  API_ERROR_CODE.REQUEST_BODY_VALIDATION,
  API_ERROR_CODE.CHAT_RUN_IN_PROGRESS,
  API_ERROR_CODE.AGENT_BUSY,
  API_ERROR_CODE.AGENT_CONVERSATION_WAITING_FOR_APPROVAL,
]

const SEND_ERRORS = {
  [API_ERROR_CODE.AGENT_MESSAGE_CONFLICT]: 'agent.messageConflict',
  [API_ERROR_CODE.CHAT_RUN_IN_PROGRESS]: 'agent.replyInProgress',
  [API_ERROR_CODE.AGENT_BUSY]: 'agent.agentsBusy',
  [API_ERROR_CODE.AGENT_CONVERSATION_WAITING_FOR_APPROVAL]:
    'agent.conversationWaitingForApproval',
}

// Another session changed the conversation, so a refusal re-reads it.
const CONVERSATION_CHANGED_ERRORS = [
  API_ERROR_CODE.CHAT_RUN_IN_PROGRESS,
  API_ERROR_CODE.AGENT_CONVERSATION_WAITING_FOR_APPROVAL,
  API_ERROR_CODE.AGENT_TOOL_APPROVAL_NOT_PENDING,
]

// Each list filter as conversation list query parameters, and as a local check.
export const CONVERSATION_FILTERS = {
  all: { params: {}, matches: () => true },
  waiting: {
    params: { has_pending_approvals: true },
    matches: (conversation) => conversation.pending_approval_count > 0,
  },
  failed: {
    params: { last_reply_failed: true },
    matches: ({ last_reply_failed: failed }) => failed,
  },
  pinned: { params: { pinned: true }, matches: ({ pinned }) => pinned },
  private: { params: { shared: false }, matches: ({ shared }) => !shared },
  shared: { params: { shared: true }, matches: ({ shared }) => shared },
  triggered: {
    params: { started_by_trigger: true },
    matches: ({ started_by_trigger: startedByTrigger }) => startedByTrigger,
  },
  visitors: {
    params: { started_by_channel: true },
    matches: ({ started_by_channel: startedByChannel }) => startedByChannel,
  },
}

/** Page-local conversations, private or shared, gated by the Agent configuration. */
export function useAgentConversations(agent, configuration) {
  const store = useStore()
  const { $client, $hasPermission, $i18n, $registry } = useNuxtApp()
  const service = AgentApplicationService($client)
  const applicationService = ApplicationService($client)
  const runType = $registry.get('chatRunType', AGENT_RUN_TYPE)
  const permission = (operation) =>
    Boolean(
      agent.value &&
      $hasPermission(operation, agent.value, agent.value.workspace.id)
    )

  const canReadConversations = computed(() =>
    permission('agent_application.read_conversations')
  )
  const canCreateConversation = computed(() =>
    permission('agent_application.create_conversation')
  )
  const canCreateMessage = computed(() =>
    permission('agent_application.create_message')
  )
  const canUpdateConversation = computed(() =>
    permission('agent_application.update_conversation')
  )
  const canDeleteConversation = computed(() =>
    permission('agent_application.delete_conversation')
  )
  // Shared conversations are changed only by whoever may update the agent.
  const canUpdateAgent = computed(() => permission('application.update'))

  // Every conversation down to `loadedUntil`, pinned first, then newest first.
  const conversations = ref([])
  const conversationFilter = ref('all')
  // Changing the list filter must keep the open conversation and its draft.
  const unlistedConversation = ref(null)
  const localConversations = ref([])
  // Where the next page continues, null once every conversation is loaded.
  const conversationsCursor = ref(null)
  let loadedUntil = null
  const conversationsNext = computed(() => Boolean(conversationsCursor.value))
  // The first load starts on mount, so the server renders the same pending state.
  const conversationsLoading = ref(canReadConversations.value)
  const conversationsError = ref(false)
  const selectedUuid = ref(null)
  const histories = reactive({})
  const drafts = reactive({})

  let scope = 0
  let conversationsRequest = 0
  let lastConversationsRead = () => {}
  let conversationsReloadPending = false
  // Changes since a list read started, whose older copy would undo them.
  let conversationChanges = 0

  const conversationItems = computed(() => [
    ...conversations.value.filter((item) => item.pinned && matchesFilter(item)),
    ...localConversations.value.filter(
      (item) =>
        conversationFilter.value === 'all' && drafts[item.uuid]?.content.trim()
    ),
    ...conversations.value.filter(
      (item) => !item.pinned && matchesFilter(item)
    ),
  ])
  const selectedConversation = computed(() =>
    [
      ...localConversations.value,
      ...conversations.value,
      unlistedConversation.value,
    ].find((item) => item?.uuid === selectedUuid.value)
  )
  const currentHistory = computed(() => histories[selectedUuid.value] || null)
  const currentDraft = computed(() => drafts[selectedUuid.value] || null)
  const findConversation = (conversationUuid) =>
    conversations.value.find((item) => item.uuid === conversationUuid) ||
    (unlistedConversation.value?.uuid === conversationUuid
      ? unlistedConversation.value
      : null)
  const isInLoadedRange = (conversation) =>
    !conversationsCursor.value || byListPosition(conversation, loadedUntil) <= 0

  const replyFollower = computed(() => {
    const id = selectedConversation.value?.id
    if (!id) return null
    const followers = store.getters['chatRuns/getFollowersOfChat'](
      AGENT_RUN_TYPE,
      id
    )
    return followers.find((follower) => !follower.finished) || null
  })

  // A refusal expires with the running reply, including in an inactive chat.
  const sendError = computed(() => {
    const error = currentDraft.value?.error || null
    return error === SEND_ERRORS[API_ERROR_CODE.CHAT_RUN_IN_PROGRESS] &&
      !replyFollower.value
      ? null
      : error
  })
  const canApprove = computed(() =>
    permission('agent_application.approve_tool_calls')
  )
  const canContinueTriggered = computed(() =>
    permission('agent_application.continue_triggered_conversation')
  )
  const managesSelected = computed(
    () =>
      Boolean(selectedConversation.value) &&
      managesConversation(
        selectedConversation.value,
        store.getters['auth/getUserId'],
        canUpdateAgent.value
      )
  )
  const canWriteSelected = computed(() => {
    const conversation = selectedConversation.value
    if (!conversation || !canReadConversations.value) return false
    // An example stays as it came, so it carries nothing of this workspace out.
    if (conversation.is_example) return false
    if (conversation.is_test) {
      return (
        !conversation.started_by_channel &&
        conversation.owner?.id === store.getters['auth/getUserId'] &&
        canCreateMessage.value
      )
    }
    if (conversation.started_by_channel) return false
    if (conversation.started_by_trigger) return canContinueTriggered.value
    return (
      canCreateMessage.value &&
      (!conversation.local || canCreateConversation.value)
    )
  })
  // A running reply is the newest message, and who asked for it may stop it.
  const canStopSelected = computed(
    () =>
      managesSelected.value ||
      currentHistory.value?.items.at(-1)?.sender?.id ===
        store.getters['auth/getUserId']
  )
  // Sending is blocked while a reply waits, so the waiting reply is the newest.
  const pendingApprovalCount = computed(
    () => pendingApprovals(currentHistory.value?.items.at(-1)).length
  )
  const waitingForApproval = computed(() => pendingApprovalCount.value > 0)
  // A switch-off cancels such a reply with an event that carries no run.
  const waitingForPreviousRun = computed(() => {
    const reply = currentHistory.value?.items.at(-1)
    return reply?.status === AGENT_REPLY_STATUS.QUEUED && !reply.run_id
  })
  const canSend = computed(
    () =>
      configuration.readyToSend.value &&
      canWriteSelected.value &&
      // Sending appends to the newest page, so only that page must be loaded.
      (!currentHistory.value || currentHistory.value.page > 0) &&
      !currentDraft.value?.sending &&
      !replyFollower.value &&
      !waitingForApproval.value
  )
  const canReviewPending = computed(
    () =>
      configuration.readyToSend.value &&
      canReadConversations.value &&
      canApprove.value
  )
  const canDecide = computed(
    () => canReviewPending.value && Boolean(selectedConversation.value)
  )
  // The owner of a private conversation may ask others to decide its held steps.
  const canAskForApproval = computed(
    () =>
      waitingForApproval.value &&
      managesSelected.value &&
      !selectedConversation.value.shared &&
      !selectedConversation.value.local
  )
  const decidingReplies = reactive(new Set())
  const scopeIsCurrent = (currentScope) => scope === currentScope

  function ensureDraft(conversationUuid) {
    if (!drafts[conversationUuid]) {
      drafts[conversationUuid] = {
        content: '',
        sending: false,
        error: null,
        // Kept immutable so a retry cannot duplicate an already accepted message.
        submission: null,
      }
    }
    return drafts[conversationUuid]
  }

  function createLocalConversation() {
    if (!canCreateConversation.value || !canReadConversations.value) return
    const conversationUuid = uuid()
    localConversations.value.unshift({
      uuid: conversationUuid,
      title: '',
      local: true,
    })
    selectedUuid.value = conversationUuid
    ensureDraft(conversationUuid)
  }

  function newConversation() {
    if (configuration.readyToSend.value) createLocalConversation()
  }

  /** Keep the newest copy of each conversation, newest first. */
  function mergeConversations(incoming) {
    conversationChanges++
    const known = new Map(conversations.value.map((item) => [item.uuid, item]))
    for (const conversation of incoming) {
      const current = known.get(conversation.uuid)
      if (!current) {
        known.set(conversation.uuid, conversation)
      } else if (byNewest(current, conversation) >= 0) {
        Object.assign(current, conversation)
      }
    }
    conversations.value = [...known.values()].sort(byListPosition)
  }

  /**
   * Read the page after `cursor`, or with `reload` every page down to
   * `loadedUntil` again, dropping the conversations they no longer list.
   */
  async function fetchConversations(cursor = null, reload = false) {
    if (!canReadConversations.value) return
    const currentScope = scope
    const agentId = agent.value.id
    const request = ++conversationsRequest
    const changes = conversationChanges
    const until = loadedUntil
    lastConversationsRead = () => fetchConversations(cursor, reload)
    conversationsLoading.value = true
    conversationsError.value = false
    try {
      const results = []
      let data
      do {
        ;({ data } = await service.getConversations(
          agentId,
          data ? data.next_cursor : cursor,
          {
            realtimeRecovery: reload,
            ...CONVERSATION_FILTERS[conversationFilter.value].params,
          }
        ))
        if (
          !scopeIsCurrent(currentScope) ||
          request !== conversationsRequest ||
          !canReadConversations.value
        ) {
          return
        }
        results.push(...data.results)
      } while (
        reload &&
        data.next_cursor &&
        until &&
        data.results.length &&
        byListPosition(data.results.at(-1), until) < 0
      )
      if (changes !== conversationChanges) {
        return fetchConversations(cursor, reload)
      }
      // Unpinning and filters also drop conversations, so only a 404 means deleted.
      if (reload) {
        const listed = new Set(results.map(({ uuid }) => uuid))
        conversations.value
          .filter(({ uuid }) => !listed.has(uuid))
          .forEach(({ uuid }) => unlistConversation(uuid))
      }
      mergeConversations(results)
      conversationsCursor.value = data.next_cursor
      if (results.length)
        loadedUntil = pick(results.at(-1), ['pinned', 'updated_on', 'id'])
    } catch {
      if (scopeIsCurrent(currentScope) && request === conversationsRequest) {
        conversationsError.value = true
      }
    } finally {
      if (scopeIsCurrent(currentScope) && request === conversationsRequest) {
        conversationsLoading.value = false
        if (conversationsReloadPending) {
          conversationsReloadPending = false
          reloadConversations()
        }
      }
    }
  }

  function matchesFilter(conversation) {
    return CONVERSATION_FILTERS[conversationFilter.value].matches(conversation)
  }

  function unlistConversation(conversationUuid) {
    if (selectedUuid.value === conversationUuid) {
      unlistedConversation.value = findConversation(conversationUuid)
    }
    conversations.value = conversations.value.filter(
      (item) => item.uuid !== conversationUuid
    )
  }

  function isInOrder(listed, index) {
    return (
      (index === 0 || byListPosition(listed[index - 1], listed[index]) < 0) &&
      (index === listed.length - 1 ||
        byListPosition(listed[index], listed[index + 1]) < 0)
    )
  }

  /**
   * List a known conversation where the filter and the loaded pages put it, or
   * unlist it. Beyond the loaded pages, the next page lists it.
   */
  function placeConversation(conversation) {
    conversationChanges++
    const listed = conversations.value
    const index = listed.findIndex((item) => item.uuid === conversation.uuid)
    const belongs = matchesFilter(conversation) && isInLoadedRange(conversation)
    if (belongs && index !== -1 && isInOrder(listed, index)) return
    if (index !== -1) listed.splice(index, 1)
    if (!belongs) {
      if (selectedUuid.value === conversation.uuid) {
        unlistedConversation.value = conversation
      }
      return
    }
    if (unlistedConversation.value?.uuid === conversation.uuid) {
      unlistedConversation.value = null
    }
    const position = listed.findIndex(
      (item) => byListPosition(conversation, item) < 0
    )
    listed.splice(position === -1 ? listed.length : position, 0, conversation)
  }

  /** Take a conversation's newest copy, listed where it now belongs. */
  function receiveConversation(incoming) {
    const current = findConversation(incoming.uuid)
    if (!current) return placeConversation(incoming)
    if (byNewest(current, incoming) >= 0) Object.assign(current, incoming)
    placeConversation(current)
  }

  async function setConversationFilter(value) {
    if (value === conversationFilter.value) return
    unlistedConversation.value = selectedConversation.value?.local
      ? null
      : selectedConversation.value
    conversationFilter.value = value
    conversations.value = []
    conversationsCursor.value = null
    loadedUntil = null
    conversationsReloadPending = false
    return fetchConversations()
  }

  /** Read the loaded conversations again after missing events that changed them. */
  function reloadConversations() {
    if (conversationsLoading.value) {
      conversationsReloadPending = true
      return
    }
    return fetchConversations(null, true)
  }

  /** Follow the conversation's reply, and resume replies a logout suspended. */
  function followReplies(conversation, newestMessage) {
    if (!conversation?.id) return
    const runIds = new Set(
      store.getters['chatRuns/getFollowersOfChat'](
        AGENT_RUN_TYPE,
        conversation.id
      )
        .filter((follower) => !follower.finished)
        .map((follower) => follower.runId)
    )
    for (const runId of [newestMessage?.run_id, conversation.run_id]) {
      if (runId) runIds.add(runId)
    }
    runIds.forEach((runId) =>
      store.dispatch('chatRuns/follow', {
        runId,
        runType: AGENT_RUN_TYPE,
        chatId: conversation.id,
      })
    )
  }

  function loadMoreConversations() {
    return fetchConversations(conversationsCursor.value)
  }

  function retryConversations() {
    return lastConversationsRead()
  }

  async function fetchMessages(conversationUuid, page = 1) {
    if (!canReadConversations.value) return
    const currentScope = scope
    const agentId = agent.value.id
    if (!histories[conversationUuid]) {
      histories[conversationUuid] = {
        items: [],
        page: 0,
        next: false,
        loading: false,
        error: false,
        stale: false,
        refreshError: false,
        request: 0,
      }
    }
    const history = histories[conversationUuid]
    if (history.loading) return
    const request = ++history.request
    history.loading = true
    history.error = false
    try {
      // The rows of a reply being written must be as fresh as its run.
      const { data } = await service.getMessages(
        agentId,
        conversationUuid,
        page,
        page === 1 && Boolean(findConversation(conversationUuid)?.run_id)
      )
      if (
        !scopeIsCurrent(currentScope) ||
        history.request !== request ||
        !canReadConversations.value
      )
        return
      history.items = mergeMessages(data.results, page > 1 ? history.items : [])
      history.page = page
      history.next = Boolean(data.next)
      if (page === 1) {
        followReplies(findConversation(conversationUuid), data.results.at(-1))
      }
    } catch (error) {
      if (scopeIsCurrent(currentScope) && history.request === request) {
        history.error = true
        if (isDeletedElsewhere(error)) removeConversation(conversationUuid)
      }
    } finally {
      if (scopeIsCurrent(currentScope) && history.request === request) {
        history.loading = false
        if (history.stale) refreshMessages(conversationUuid)
      }
    }
  }

  async function refreshMessages(conversationUuid) {
    const history = histories[conversationUuid]
    if (!history || !canReadConversations.value) return
    history.stale = true
    if (history.loading || drafts[conversationUuid]?.sending) return

    const currentScope = scope
    const agentId = agent.value.id
    const request = ++history.request
    const knownMessages = new Set(history.items.map(({ uuid }) => uuid))
    history.stale = false
    history.loading = true
    history.error = false
    history.refreshError = false
    const latest = []
    let page = 1
    try {
      while (true) {
        const { data } = await service.getMessages(
          agentId,
          conversationUuid,
          page,
          true
        )
        if (
          !scopeIsCurrent(currentScope) ||
          history.request !== request ||
          !canReadConversations.value
        )
          return
        latest.push(...data.results)
        if (
          !data.next ||
          !knownMessages.size ||
          data.results.some(({ uuid }) => knownMessages.has(uuid))
        ) {
          // Refresh reply outcomes while retaining older pages and accepted sends.
          history.items = mergeMessages(history.items, latest)
          history.page = page
          history.next = Boolean(data.next)
          const conversation = findConversation(conversationUuid)
          if (conversation) {
            applyConversationValues(conversation, {
              pending_approval_count: pendingApprovals(history.items.at(-1))
                .length,
            })
          }
          followReplies(conversation, history.items.at(-1))
          break
        }
        page++
      }
    } catch (error) {
      if (scopeIsCurrent(currentScope) && history.request === request) {
        history.error = true
        history.refreshError = true
        if (isDeletedElsewhere(error)) removeConversation(conversationUuid)
      }
    } finally {
      if (scopeIsCurrent(currentScope) && history.request === request) {
        history.loading = false
        if (history.stale) refreshMessages(conversationUuid)
      }
    }
  }

  // A failed page keeps the last loaded page number, so this also retries it.
  function loadMoreMessages() {
    if (currentHistory.value.refreshError) {
      return refreshMessages(selectedUuid.value)
    }
    return fetchMessages(selectedUuid.value, currentHistory.value.page + 1)
  }

  function selectConversation(conversation) {
    selectedUuid.value = conversation.uuid
    ensureDraft(conversation.uuid)
    if (!conversation.local && !histories[conversation.uuid]?.page) {
      fetchMessages(conversation.uuid)
    } else if (histories[conversation.uuid]?.stale) {
      refreshMessages(conversation.uuid)
    }
  }

  function updateMessage(content) {
    if (!currentDraft.value || currentDraft.value.submission) return
    currentDraft.value.content = content
  }

  async function sendMessage() {
    if (!canSend.value || !currentDraft.value?.content.trim()) return
    const currentScope = scope
    const agentId = agent.value.id
    const conversation = selectedConversation.value
    const conversationUuid = conversation.uuid
    const draft = currentDraft.value
    if (!draft.submission) {
      draft.submission = { uuid: uuid(), content: draft.content }
    }
    const submission = { ...draft.submission }
    draft.sending = true
    draft.error = null
    try {
      const { data } = conversation.local
        ? await service.createConversation(agentId, {
            uuid: conversationUuid,
            message_uuid: submission.uuid,
            content: submission.content,
          })
        : await service.createMessage(agentId, conversationUuid, submission)
      if (!scopeIsCurrent(currentScope) || !canReadConversations.value) return
      // Deleted while sending, so it must not come back.
      if (drafts[conversationUuid] !== draft) return
      receiveConversation(data.conversation)
      localConversations.value = localConversations.value.filter(
        (item) => item.uuid !== conversationUuid
      )
      const sent = [data.message, data.reply].filter(Boolean)
      const history = histories[conversationUuid]
      if (history) {
        history.items = mergeMessages(history.items, sent)
      } else {
        histories[conversationUuid] = {
          items: sent,
          page: 1,
          next: false,
          loading: false,
          error: false,
          stale: false,
          refreshError: false,
          request: 0,
        }
      }
      draft.content = ''
      draft.submission = null
      followReplies(data.conversation, data.reply)
    } catch (error) {
      if (!scopeIsCurrent(currentScope)) return
      if (isDeletedElsewhere(error)) return removeConversation(conversationUuid)
      const code = error.response?.data?.error
      draft.error = SEND_ERRORS[code] || 'agent.messageSaveError'
      // The server rejected the message outright, so it can be edited and resent.
      if (REJECTED_MESSAGE_ERRORS.includes(code)) draft.submission = null
      if (code === API_ERROR_CODE.AGENT_NOT_READY) {
        await configuration.refreshConfiguration()
      }
      if (CONVERSATION_CHANGED_ERRORS.includes(code) && !conversation.local) {
        await refreshMessages(conversationUuid)
      }
    } finally {
      if (scopeIsCurrent(currentScope)) {
        draft.sending = false
        if (histories[conversationUuid]?.stale)
          refreshMessages(conversationUuid)
      }
    }
  }

  /** Decide held steps of a reply, then follow the run that resumes it. */
  async function decideApprovals(
    reply,
    decisions,
    { alwaysAllow } = {},
    conversationUuid = selectedUuid.value
  ) {
    if (
      !canReviewPending.value ||
      !conversationUuid ||
      decidingReplies.has(reply.uuid)
    )
      return
    const currentScope = scope
    const application = agent.value
    const agentId = application.id
    decidingReplies.add(reply.uuid)
    try {
      const { data } = await service.decideApprovals(
        agentId,
        conversationUuid,
        decisions,
        { alwaysAllow }
      )
      if (!scopeIsCurrent(currentScope) || !canReadConversations.value) return
      // The application_updated event skips the socket that sent the request.
      if (alwaysAllow) configuration.fetchConfiguration(true)
      const history = histories[conversationUuid]
      if (history) history.items = mergeMessages(history.items, [data])
      // Another tab can have supplied a newer decision before this response.
      const latest = history?.items.at(-1) || data
      const conversation = findConversation(conversationUuid)
      if (conversation) {
        applyConversationValues(conversation, {
          pending_approval_count: pendingApprovals(latest).length,
        })
      }
      if (latest.run_id && conversation) {
        conversation.run_id = latest.run_id
        followReplies(conversation, latest)
      }
      return history?.items.find((item) => item.uuid === data.uuid) || data
    } catch (error) {
      const code = error.response?.data?.error
      if (!scopeIsCurrent(currentScope)) return
      if (SEND_ERRORS[code]) {
        error.handler.notifyIf(
          null,
          new ResponseErrorMessage(
            $i18n.t('clientHandler.notCompletedTitle'),
            $i18n.t(SEND_ERRORS[code])
          )
        )
      } else {
        notifyIf(error)
      }
      if (code === API_ERROR_CODE.AGENT_NOT_READY) {
        await configuration.refreshConfiguration()
      } else if (alwaysAllow) {
        // A failed response can still have committed the Agent-wide policy change.
        await configuration.fetchConfiguration(true)
      }
      // A failed response doesn't say whether the decision committed. Read the
      // existing application endpoint; successful decisions use the count event.
      await Promise.all([
        refreshMessages(conversationUuid),
        applicationService
          .get(agentId, { realtimeRecovery: true })
          .then(({ data }) => {
            if (
              scopeIsCurrent(currentScope) &&
              store.getters['application/get'](agentId) === application
            ) {
              store.dispatch('application/forceUpdate', {
                application,
                data: { pending_count: data.pending_count },
              })
            }
          })
          // Keep the last known count if recovery fails; a later event updates it.
          .catch(() => {}),
      ])
    } finally {
      decidingReplies.delete(reply.uuid)
    }
  }

  function openPendingConversation(conversation) {
    if (!findConversation(conversation.uuid))
      unlistedConversation.value = conversation
    selectConversation(conversation)
  }

  async function updateConversation(conversation, values) {
    const fields = Object.keys(values)
    const previous = pick(conversation, fields)
    applyConversationValues(conversation, values)
    try {
      const { data } = await service.updateConversation(
        agent.value.id,
        conversation.uuid,
        values
      )
      // A filter switch can have replaced the object this request changed.
      receiveConversation(data)
    } catch (error) {
      revertConversationValues(conversation, previous)
      if (isDeletedElsewhere(error)) removeConversation(conversation.uuid)
      else notifyIf(error)
    }
  }

  async function shareConversation(conversation) {
    applyConversationValues(conversation, { shared: true })
    try {
      const { data } = await service.shareConversation(
        agent.value.id,
        conversation.uuid
      )
      receiveConversation(data)
    } catch (error) {
      revertConversationValues(conversation, { shared: false })
      if (isDeletedElsewhere(error)) removeConversation(conversation.uuid)
      else notifyIf(error)
    }
  }

  /** Change values locally, moving the conversation only if it is listed. */
  function applyConversationValues(conversation, values) {
    conversationChanges++
    Object.assign(conversation, values)
    // An unlisted copy can be stale, so only a server copy lists it again.
    if (conversations.value.includes(conversation)) {
      placeConversation(conversation)
    }
  }

  /** Undo a failed local change, listing the conversation again if it left. */
  function revertConversationValues(conversation, previous) {
    Object.assign(conversation, previous)
    // A filter switch can have loaded a newer copy, which is kept.
    const known = findConversation(conversation.uuid)
    if (!known || known === conversation) placeConversation(conversation)
  }

  function isDeletedElsewhere(error) {
    return (
      error.response?.data?.error ===
      API_ERROR_CODE.AGENT_CONVERSATION_DOES_NOT_EXIST
    )
  }

  /** Drop a conversation, selecting the one that takes its place in the list. */
  function removeConversation(conversationUuid) {
    const removed = findConversation(conversationUuid)
    let index = conversationItems.value.findIndex(
      (item) => item.uuid === conversationUuid
    )
    // A selected conversation the filter hides continues with the one after it.
    if (index === -1 && removed) {
      index = conversationItems.value.findIndex(
        (item) => !item.local && byListPosition(removed, item) < 0
      )
    }
    conversationChanges++
    conversations.value = conversations.value.filter(
      (item) => item.uuid !== conversationUuid
    )
    if (unlistedConversation.value?.uuid === conversationUuid)
      unlistedConversation.value = null
    delete histories[conversationUuid]
    delete drafts[conversationUuid]
    if (selectedUuid.value !== conversationUuid) return
    const next =
      conversationItems.value[index] || conversationItems.value.at(-1)
    selectedUuid.value = null
    if (next) selectConversation(next)
    else createLocalConversation()
  }

  async function deleteConversation(conversation) {
    try {
      await service.deleteConversation(agent.value.id, conversation.uuid)
    } catch (error) {
      if (isDeletedElsewhere(error)) removeConversation(conversation.uuid)
      else notifyIf(error)
      return
    }
    await removeTrashedConversation(conversation)
  }

  /** Remove the owner from a private conversation the others keep. */
  async function leaveConversation(conversation) {
    let trashed
    try {
      ;({
        data: { trashed },
      } = await service.leaveConversation(agent.value.id, conversation.uuid))
    } catch (error) {
      if (isDeletedElsewhere(error)) removeConversation(conversation.uuid)
      else notifyIf(error)
      return
    }
    if (trashed) await removeTrashedConversation(conversation)
    else removeConversation(conversation.uuid)
  }

  async function removeTrashedConversation(conversation) {
    removeConversation(conversation.uuid)
    await store.dispatch('toast/restore', {
      trash_item_type: 'agent_conversation',
      trash_item_id: conversation.id,
    })
  }

  /** Add people who may decide the held steps of the waiting reply. */
  async function requestApproval(userIds) {
    const conversation = selectedConversation.value
    try {
      const { data } = await service.requestApproval(
        agent.value.id,
        conversation.uuid,
        userIds
      )
      receiveConversation(data)
    } catch (error) {
      if (isDeletedElsewhere(error)) removeConversation(conversation.uuid)
      else notifyIf(error)
    }
  }

  async function stopReply() {
    const runId = replyFollower.value?.runId
    if (!runId || !canStopSelected.value) return
    try {
      await store.dispatch('chatRuns/cancelRun', runId)
    } catch (error) {
      notifyIf(error)
    }
  }

  function clearConversations() {
    ++conversationsRequest
    conversations.value = []
    unlistedConversation.value = null
    conversationFilter.value = 'all'
    conversationsCursor.value = null
    loadedUntil = null
    conversationsReloadPending = false
    localConversations.value = []
    selectedUuid.value = null
    Object.keys(histories).forEach((key) => delete histories[key])
    Object.keys(drafts).forEach((key) => delete drafts[key])
  }

  function reset() {
    ++scope
    clearConversations()
    conversationsLoading.value = false
    conversationsError.value = false
  }

  createLocalConversation()
  onMounted(() => fetchConversations())
  watch([() => agent.value?.id, () => store.state.auth.user?.id], () => {
    reset()
    createLocalConversation()
    fetchConversations()
  })
  watch(canReadConversations, (allowed) => {
    if (allowed) fetchConversations()
    else clearConversations()
  })
  watch(
    () => agent.value?._?.conversationUpdate,
    (update) => {
      if (!update || !canReadConversations.value) return
      if (update.kind === 'deleted') return removeConversation(update.uuid)
      const conversation = findConversation(update.uuid)
      // A listed copy takes only what changed, as a rename or pin can arrive later.
      if (!conversations.value.includes(conversation)) {
        receiveConversation(update.conversation)
      } else if (update.kind === 'updated') {
        applyConversationValues(conversation, update.values)
      } else {
        const activity = pick(update.conversation, [
          'id',
          'uuid',
          'run_id',
          'updated_on',
          'pending_approval_count',
          'last_reply_failed',
        ])
        if (byNewest(conversation, activity) >= 0) {
          applyConversationValues(conversation, activity)
        }
      }
      if (!conversation || update.kind === 'updated') return
      if (update.uuid === selectedUuid.value) {
        followReplies(conversation)
        // A followed run's finished record brings its approvals with the reply.
        const followingRun = Boolean(
          update.conversation.run_id || replyFollower.value
        )
        const shownCardIsStale =
          update.conversation.pending_approval_count !==
          pendingApprovalCount.value
        if (!followingRun && (waitingForPreviousRun.value || shownCardIsStale))
          refreshMessages(update.uuid)
      } else if (histories[update.uuid]) histories[update.uuid].stale = true
    },
    // Each event applies to its conversation, even if several arrive in one tick.
    { flush: 'sync' }
  )
  // A reply another session started needs its prompt and its own row.
  watch(
    () => {
      const runId = replyFollower.value?.runId
      const history = currentHistory.value
      return Boolean(
        runId &&
        history?.page &&
        !currentDraft.value?.sending &&
        !history.items.some((message) => message.run_id === runId)
      )
    },
    (missing) => {
      if (missing) refreshMessages(selectedUuid.value)
    }
  )
  function unsubscribeFromConversation() {
    const chatId = store.state.chatRuns.subscriptions[AGENT_RUN_TYPE]
    if (chatId === undefined) return
    store.dispatch('chatRuns/unsubscribeFromChat', {
      runType: AGENT_RUN_TYPE,
      chatId,
    })
  }
  watch(
    () => selectedConversation.value?.id,
    (id) => {
      if (id) {
        store.dispatch('chatRuns/subscribeToChat', {
          runType: AGENT_RUN_TYPE,
          chatId: id,
        })
      } else {
        unsubscribeFromConversation()
      }
    }
  )
  const stopListening = runType.listen({
    /** Apply the saved reply its run ended with, or read it when it has none. */
    replyFinished(follower) {
      const conversation = [
        ...conversations.value,
        unlistedConversation.value,
      ].find((item) => item?.id === follower.chatId)
      if (!conversation) return
      if (conversation.run_id === follower.runId) conversation.run_id = null
      const history = histories[conversation.uuid]
      const saved = follower.view.message
      const row =
        saved && history?.items.find((message) => message.uuid === saved.uuid)
      if (row) {
        history.items = mergeMessages(history.items, [saved])
        // Older finish events only describe failures through their steps.
        const hasDiagnostics =
          saved.has_tool_errors ??
          saved.steps?.some((step) => step?.status === STEP_STATUS.FAILED)
        if (!canUpdateAgent.value || !hasDiagnostics) return
      }
      if (conversation.uuid === selectedUuid.value)
        refreshMessages(conversation.uuid)
      else if (history) history.stale = true
    },
    /** Events missed while the websocket was down change lists and histories. */
    chatReconnected(chatId) {
      reloadConversations()
      for (const [conversationUuid, history] of Object.entries(histories)) {
        if (conversationUuid !== selectedUuid.value) history.stale = true
      }
      const conversation = [
        ...conversations.value,
        unlistedConversation.value,
      ].find((item) => item?.id === chatId)
      if (conversation) refreshMessages(conversation.uuid)
    },
  })
  onBeforeUnmount(reset)
  onBeforeUnmount(unsubscribeFromConversation)
  onBeforeUnmount(stopListening)

  return {
    canReadConversations,
    canCreateConversation,
    canUpdateConversation,
    canDeleteConversation,
    canUpdateAgent,
    conversationItems,
    conversationFilter,
    setConversationFilter,
    conversationsLoading,
    conversationsError,
    conversationsNext,
    selectedUuid,
    selectedConversation,
    currentHistory,
    currentDraft,
    replyFollower,
    sendError,
    canWriteSelected,
    canStopSelected,
    canSend,
    pendingApprovalCount,
    waitingForApproval,
    canApprove,
    canDecide,
    decidingReplies,
    newConversation,
    selectConversation,
    loadMoreConversations,
    retryConversations,
    loadMoreMessages,
    updateMessage,
    sendMessage,
    decideApprovals,
    openPendingConversation,
    canReviewPending,
    stopReply,
    updateConversation,
    shareConversation,
    deleteConversation,
    leaveConversation,
    requestApproval,
    canAskForApproval,
  }
}
