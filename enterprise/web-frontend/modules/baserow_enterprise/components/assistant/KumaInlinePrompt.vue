<template>
  <div
    v-if="isAvailable"
    class="kuma-inline-prompt"
    :class="{
      'kuma-inline-prompt--open': isCardShown && !inlineHost && !sidebar,
    }"
  >
    <template
      v-if="!showChatProgress && (!isCardShown || sidebar || inlineHost)"
    >
      <span
        v-if="withDivider"
        class="kuma-inline-prompt__divider"
        aria-hidden="true"
      ></span>
      <button
        ref="trigger"
        v-tooltip="iconOnly && !isCardShown ? buttonLabel : null"
        type="button"
        :aria-label="iconOnly ? buttonLabel : undefined"
        :aria-expanded="isCardShown"
        :disabled="state === 'working'"
        class="kuma-inline-prompt__link"
        :class="{ 'kuma-inline-prompt__link--icon': iconOnly }"
        @click="isCardShown ? closePrompt() : openPrompt()"
      >
        <i class="iconoir-sparks kuma-inline-prompt__sparks"></i>
        <span v-if="!iconOnly">{{ buttonLabel }}</span>
      </button>
    </template>

    <Teleport :to="inlineHost || 'body'" :disabled="!inlineHost">
      <div
        v-if="showChatProgress"
        role="status"
        class="kuma-inline-prompt__working kuma-inline-prompt__working--compact"
      >
        <ChatTyping />
        {{
          $t(
            applying
              ? 'kumaInlinePrompt.applying'
              : 'kumaInlinePrompt.chatWorking'
          )
        }}
      </div>
      <div
        v-else-if="state === 'done'"
        role="status"
        class="kuma-inline-prompt__done"
      >
        <span class="kuma-inline-prompt__done-summary">
          <i class="iconoir-sparks kuma-inline-prompt__sparks"></i>
          {{ summary }}
        </span>
        <span class="kuma-inline-prompt__done-actions">
          <ButtonText
            v-if="undoGroup"
            button-type="button"
            type="primary"
            size="small"
            @click="undo()"
          >
            {{ $t('kumaInlinePrompt.undo') }}
          </ButtonText>
          <ButtonIcon
            icon="iconoir-xmark"
            type="secondary"
            size="small"
            :aria-label="$t('kumaInlinePrompt.dismiss')"
            button-type="button"
            @click="dismiss()"
          ></ButtonIcon>
        </span>
      </div>

      <div v-if="isCardShown && !sidebar" class="kuma-inline-prompt__card">
        <div class="kuma-inline-prompt__header">
          <span class="kuma-inline-prompt__title">
            <i class="iconoir-sparks kuma-inline-prompt__sparks"></i>
            {{ [title, label].filter(Boolean).join(' · ') }}
          </span>
          <ButtonText
            v-if="state === 'open'"
            icon="iconoir-xmark"
            type="secondary"
            size="small"
            :aria-label="$t('kumaInlinePrompt.close')"
            button-type="button"
            @click.prevent="closePrompt()"
          />
        </div>

        <template v-if="state === 'open'">
          <FormTextarea
            ref="textarea"
            v-model="prompt"
            class="kuma-inline-prompt__textarea"
            auto-expandable
            :min-rows="2"
            :max-rows="6"
            :aria-label="placeholder"
            :placeholder="placeholder"
            :maxlength="2000"
            @keydown.enter.exact="handleEnter"
            @keydown.esc.prevent="closePrompt()"
          />
          <div
            v-if="suggestions.length"
            class="kuma-inline-prompt__suggestions"
          >
            <button
              v-for="suggestion in suggestions"
              :key="suggestion.key || suggestion.label || suggestion"
              type="button"
              class="kuma-inline-prompt__suggestion"
              @click="pickSuggestion(suggestion)"
            >
              <span>{{ suggestion.label || suggestion }}</span>
              <i
                v-if="!suggestion.prompt"
                :class="
                  suggestion.apply ? 'iconoir-check' : 'iconoir-arrow-right'
                "
                aria-hidden="true"
              ></i>
            </button>
          </div>
          <div
            v-if="blockedMessage"
            class="kuma-inline-prompt__notice kuma-inline-prompt__notice--warning"
          >
            <i class="iconoir-warning-triangle"></i>
            {{ blockedMessage }}
          </div>
          <div
            v-if="errorMessage"
            class="kuma-inline-prompt__notice kuma-inline-prompt__notice--error"
          >
            <i class="iconoir-warning-circle"></i>
            {{ errorMessage }}
          </div>
        </template>

        <template v-else>
          <p class="kuma-inline-prompt__request">{{ prompt }}</p>
          <div role="status" class="kuma-inline-prompt__working">
            <ChatTyping v-if="canChat" />
            <span v-else class="kuma-inline-prompt__dots" aria-hidden="true">
              <span></span><span></span><span></span>
            </span>
            {{
              applying
                ? $t('kumaInlinePrompt.applying')
                : workingLabel || $t('kumaInlinePrompt.working')
            }}
          </div>
        </template>

        <div class="kuma-inline-prompt__footer">
          <ButtonText
            v-if="canChat && state === 'open'"
            button-type="button"
            icon="iconoir-sparks"
            :disabled="!!blockedMessage"
            @click="handoff"
            >{{ $t('kumaInlinePrompt.chatAboutThis') }}</ButtonText
          >
          <span v-else class="kuma-inline-prompt__hint">{{ hint }}</span>
          <span class="kuma-inline-prompt__actions">
            <Button
              button-type="button"
              type="primary"
              size="small"
              :icon="canChat ? undefined : 'iconoir-sparks'"
              :loading="state === 'working'"
              :disabled="!canSubmit"
              @click="submit()"
            >
              {{ submitButtonLabel }}
            </Button>
          </span>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import {
  computed,
  inject,
  nextTick,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  shallowRef,
  useId,
  watch,
} from 'vue'
import { useStore } from 'vuex'
import ChatTyping from '@baserow/modules/core/components/chat/ChatTyping'
import AssistantService from '@baserow_enterprise/services/assistant'
import { isAssistantAvailable } from '@baserow_enterprise/utils/assistant'

/**
 * A small Kuma prompt shown in place, e.g. under a form: a link opens a card where
 * the user describes what they want, the assistant's action endpoint asks Kuma to
 * do it, and Kuma's summary is shown with an undo when something changed.
 *
 * The host provides what the request is about: the copy, the suggestions, a
 * message blocking the request when it can't be made yet, and the action with its
 * parameters. It's only shown when Kuma is available in the workspace, like the
 * sidebar's Kuma AI item.
 */
const props = defineProps({
  /** Whether there is something to ask Kuma about, e.g. a saved data source. */
  enabled: { type: Boolean, default: true },
  /** The link opening the card. Defaults to "Create with Kuma AI". */
  linkLabel: { type: String, default: '' },
  title: { type: String, required: true },
  placeholder: { type: String, required: true },
  submitLabel: { type: String, default: '' },
  /** Shown while Kuma works on the request. */
  workingLabel: { type: String, default: '' },
  suggestions: { type: Array, default: () => [] },
  /** Persists a prepared result, called with it and the request's parameters. */
  saveResult: { type: Function, default: null },
  /** Words a saved change for the confirmation, instead of Kuma's own summary. */
  describeResult: { type: Function, default: null },
  /** Why the request can't be sent yet. Disables the submit button. */
  blockedMessage: { type: String, default: '' },
  /**
   * The assistant action run with the user's request, e.g.
   * `update_service_filters`. It resolves `{ changed, summary }`: whether Kuma
   * changed something, which can then be undone, and what it did.
   */
  action: { type: String, required: true },
  /** The action's parameters, e.g. what it is about. */
  parameters: { type: Object, default: () => ({}) },
  /** The name of the error messages to show, see `getMessage`. */
  errorName: { type: String, default: null },
  canChat: Boolean,
  withDivider: Boolean,
  iconOnly: Boolean,
  workspace: { type: Object, default: null },
  label: { type: String, default: '' },
})

const emit = defineEmits(['active', 'completed'])

const app = useNuxtApp()
const store = useStore()
const t = (key) => app.$i18n.t(key)

// idle → open → working → done, or back to open with an error.
const state = ref('idle')
const prompt = ref('')
const applying = ref(false)
const errorMessage = ref('')
const summary = ref('')
const undoGroup = ref(null)
const textarea = ref(null)

const trigger = ref(null)
const inlineHost = shallowRef(null)
const turns = ref([])
const { target, panel } = app.$kumaEditor
const id = useId()
const sidebar = computed(() => target.value?.id === id)
const showChatProgress = computed(
  () => sidebar.value && state.value === 'working'
)
const pendingMessage = ref('')
const chatMessages = computed(() => {
  const messages = turns.value.flatMap((turn, index) => [
    { id: `request-${index}`, role: 'human', content: turn.message },
    { id: `reply-${index}`, role: 'ai', content: turn.summary },
  ])
  if (state.value === 'working') {
    messages.push(
      { id: 'request', role: 'human', content: pendingMessage.value },
      { id: 'reply', role: 'ai', loading: true }
    )
  }
  return messages
})
const buttonLabel = computed(
  () => props.linkLabel || t('kumaInlinePrompt.createWithKuma')
)
const isOverlayOpen = inject('isOverlayOpen', () => true)
const register = inject('registerChild', null)
const unregister = inject('unregisterChild', null)
const child = {
  getTeleportedElement: () => (sidebar.value ? panel.value : null),
}
onMounted(() => register?.(child))
onBeforeUnmount(() => {
  closePrompt()
  unregister?.(child)
})
let revision = 0

const isAvailable = computed(() => {
  const workspace = props.workspace || store.getters['workspace/getSelected']
  return Boolean(
    props.enabled && workspace?.id && isAssistantAvailable(app, workspace)
  )
})

const isCardShown = computed(
  () => state.value === 'open' || state.value === 'working'
)

const canSubmit = computed(
  () =>
    state.value === 'open' &&
    prompt.value.trim() !== '' &&
    !props.blockedMessage
)

watch(
  () => (props.canChat ? state.value === 'working' : isCardShown.value),
  (busy) => emit('active', busy),
  { flush: 'sync' }
)
watch(
  () => isAvailable.value && isOverlayOpen(),
  (visible) => {
    if (!visible) closePrompt()
  },
  { flush: 'sync' }
)
watch(
  () => (props.workspace || store.getters['workspace/getSelected'])?.id,
  closePrompt
)
// Adding a rule can widen the open menu behind the chat panel.
watch([sidebar, panel], ([active, element], _, onCleanup) => {
  if (!active || !element) return
  const menu = inlineHost.value?.closest('.context')
  if (!menu) return

  const fit = () => {
    const right = element.getBoundingClientRect().left - 8
    const left = Math.max(8, right - menu.offsetWidth)
    menu.style.translate = Math.min(0, left - menu.offsetLeft) + 'px'
  }
  const observer = new ResizeObserver(fit)
  observer.observe(menu)
  observer.observe(element)
  window.addEventListener('resize', fit)
  onCleanup(() => {
    observer.disconnect()
    window.removeEventListener('resize', fit)
    menu.style.translate = ''
  })
})

watch(sidebar, (open, wasOpen) => {
  if (wasOpen && !open) closePrompt()
})

const hint = computed(() => {
  if (state.value === 'working') {
    return t('kumaInlinePrompt.workingHint')
  }
  if (errorMessage.value) {
    return t('kumaInlinePrompt.tryAgainHint')
  }
  return t('kumaInlinePrompt.keyboardHint')
})

const submitButtonLabel = computed(() => {
  if (state.value === 'working') {
    return t('kumaInlinePrompt.working')
  }
  if (errorMessage.value) {
    return t('kumaInlinePrompt.tryAgain')
  }
  return props.submitLabel || t('kumaInlinePrompt.send')
})

async function focusTextarea() {
  await nextTick()
  textarea.value?.$el?.focus()
}

function openPrompt() {
  const host = trigger.value?.closest('[data-editor-prompt-host]')
  inlineHost.value =
    host?.querySelector(':scope > [data-editor-prompt-outlet]') || host
  undoGroup.value = null
  state.value = 'open'
  errorMessage.value = ''
  focusTextarea()
}

function closePrompt() {
  revision++
  applying.value = false
  if (props.canChat) prompt.value = ''
  if (sidebar.value) target.value = null
  turns.value = []
  undoGroup.value = null
  inlineHost.value = null
  state.value = 'idle'
  errorMessage.value = ''
}

/** Hides Kuma's summary, e.g. once its undo would revert something else. */
function dismiss() {
  if (state.value === 'done') {
    state.value = 'idle'
  }
}

function handoff() {
  target.value = reactive({
    id,
    prompt,
    messages: chatMessages,
    canUndo: computed(() => state.value === 'open' && !!undoGroup.value),
    undo,
    submit,
    pickSuggestion,
    label: computed(() =>
      [props.title, props.label].filter(Boolean).join(' · ')
    ),
    suggestions: computed(() => props.suggestions),
    busy: computed(() => state.value === 'working'),
    blocked: computed(() => props.blockedMessage),
    error: errorMessage,
  })
  app.$bus.$emit('toggle-right-sidebar', true)
}

function handleEnter(event) {
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  submit()
}

function pickSuggestion(suggestion) {
  if (suggestion.apply) return submit(suggestion.label, suggestion.apply)
  if (!suggestion.prompt) return submit(suggestion)
  prompt.value = suggestion.prompt
  focusTextarea()
}

async function submit(text = prompt.value, apply = null) {
  if (state.value !== 'open' || props.blockedMessage || !text.trim()) {
    return
  }
  const message = text.trim()
  pendingMessage.value = message
  if (!apply && !prompt.value.trim()) prompt.value = message
  const current = revision
  const parameters = props.parameters

  applying.value = !!apply
  state.value = 'working'
  errorMessage.value = ''
  try {
    let result = apply
      ? await apply()
      : await AssistantService(app.$client).runAction(
          props.action,
          message,
          turns.value.length
            ? { ...parameters, previous_turns: turns.value.slice(-4) }
            : parameters
        )
    if (current !== revision) return
    if (props.saveResult) {
      result = await props.saveResult(result.result, parameters)
      if (current !== revision) return
    }
    emit('completed', result.result || {})
    undoGroup.value = result.changed ? result.actionGroupId : null
    if (prompt.value.trim() === message || !sidebar.value) prompt.value = ''
    if (sidebar.value) {
      turns.value.push({ message, summary: result.summary.slice(0, 2000) })
      state.value = 'open'
      return
    }
    summary.value =
      (result.changed && props.describeResult?.(result.result || {})) ||
      result.summary
    state.value = 'done'
  } catch (error) {
    if (current !== revision) return
    state.value = 'open'
    if (!error.handler) {
      throw error
    }
    errorMessage.value = error.handler.getMessage(props.errorName).message
    error.handler.handled()
  } finally {
    if (current === revision) applying.value = false
  }
}

/** Newer changes are undone first, so Undo stays until Kuma's own change is undone. */
async function undo() {
  const group = undoGroup.value
  const data = await store.dispatch('undoRedo/undo', {
    showLoadingToast: true,
    untilActionGroupId: group,
  })
  if (!data || undoGroup.value !== group) return
  const { actions } = data
  if (actions.length && !actions.some((a) => a.action_group === group)) return
  undoGroup.value = null
  dismiss()
}

defineExpose({ dismiss })
</script>
