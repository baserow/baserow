<template>
  <button
    v-if="available"
    ref="trigger"
    v-tooltip="hasVisibleLabel || inlineTarget ? null : buttonLabel"
    type="button"
    class="kuma-context-button"
    :aria-label="hasVisibleLabel ? undefined : buttonLabel"
    :class="{ 'kuma-context-button--label': hasVisibleLabel }"
    :data-attached="selected || undefined"
    :aria-pressed="!!inlineTarget"
    @click.stop="toggle"
  >
    <i
      :class="showCloseIcon ? 'iconoir-cancel' : 'iconoir-sparks'"
      aria-hidden="true"
    ></i>
    <span v-if="hasVisibleLabel">{{ buttonLabel }}</span>
  </button>
  <Teleport
    v-if="inlineTarget"
    :to="sessionContainer || 'body'"
    :disabled="!sessionContainer"
  >
    <AssistantEditorSession
      :target="inlineTarget"
      :inline="!selected"
      @handoff="openSidebar(inlineTarget)"
    />
  </Teleport>
</template>

<script setup>
import {
  computed,
  inject,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  useId,
  watch,
  watchEffect,
} from 'vue'
import AssistantEditorSession from './AssistantEditorSession'
import { useStore } from 'vuex'
import { uuid } from '@baserow/modules/core/utils/string'
import {
  isAssistantAvailable,
  replyUndoGroup,
} from '@baserow_enterprise/utils/assistant'

const props = defineProps({
  inlineLabels: { type: Object, default: () => ({}) },
  triggerLabel: { type: String, default: '' },
  labelled: Boolean,
  suggestions: { type: Array, default: () => [] },
  enabled: { type: Boolean, default: true },
  workspace: { type: Object, default: null },
  label: { type: String, default: '' },
  title: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  blockedMessage: { type: String, default: '' },
  action: { type: String, required: true },
  parameters: { type: Object, required: true },
})
const emit = defineEmits(['active', 'completed', 'dismissed', 'opened'])
const app = useNuxtApp()
const editor = app.$kumaEditor
const store = useStore()
const workspace = computed(
  () => props.workspace || store.getters['workspace/getSelected']
)
const available = computed(
  () =>
    props.enabled &&
    workspace.value?.id &&
    isAssistantAvailable(app, workspace.value)
)
const inlineTarget = shallowRef(null)
const id = useId()
const trigger = ref(null)
const selected = computed(() => editor.target.value?.id === id)
const inlineContainer = shallowRef(null)
const sessionContainer = computed(
  () => (selected.value && editor.panel.value) || inlineContainer.value
)
const hasVisibleLabel = computed(() => props.labelled)
const showCloseIcon = computed(() => !hasVisibleLabel.value && selected.value)
const buttonLabel = computed(() => {
  if (showCloseIcon.value) return app.$i18n.t('assistantPanel.close')
  if (hasVisibleLabel.value && selected.value)
    return app.$i18n.t('kumaInlinePrompt.continuing')
  return props.triggerLabel || app.$i18n.t(`kumaPrompt.${props.action}Tooltip`)
})
const isOverlayOpen = inject('isOverlayOpen', () => true)
const register = inject('registerChild', null)
const unregister = inject('unregisterChild', null)
// The sidebar belongs to this editor for outside-click handling, including nested menus.
const child = {
  getTeleportedElement: () => (selected.value ? editor.panel.value : null),
}

// Teleported editors are positioned against the viewport, outside the resizable layout.
watchEffect(
  (onCleanup) => {
    const panel = editor.panel.value
    const origin = trigger.value?.closest('.context, .modal__wrapper')
    if (!selected.value || !panel || !origin) return
    let availableWidth
    const clearPosition = () => {
      origin.style.removeProperty('--kuma-sidebar-width')
      origin.style.removeProperty('--kuma-editor-offset')
      origin.style.removeProperty('--kuma-editor-width')
      origin.removeAttribute('data-kuma-constrained')
      availableWidth = undefined
    }
    const position = () => {
      // On phones the sidebar overlays the editor and uses the available width.
      if (window.innerWidth <= 575) {
        clearPosition()
        return
      }
      const edge = panel.getBoundingClientRect().left
      if (origin.matches('.modal__wrapper')) {
        origin.style.setProperty(
          '--kuma-sidebar-width',
          window.innerWidth - edge + 'px'
        )
      } else {
        const width = Math.max(0, edge - 16)
        if (width !== availableWidth) {
          origin.removeAttribute('data-kuma-constrained')
          availableWidth = width
        }
        if (origin.offsetWidth > width) {
          origin.style.setProperty('--kuma-editor-width', width + 'px')
          origin.setAttribute('data-kuma-constrained', '')
        }
        const left = origin.offsetLeft
        const shift = Math.min(0, edge - 8 - left - origin.offsetWidth)
        origin.style.setProperty(
          '--kuma-editor-offset',
          Math.max(8 - left, shift) + 'px'
        )
      }
    }
    const observer = new ResizeObserver(position)
    observer.observe(panel)
    observer.observe(origin)
    window.addEventListener('resize', position)
    position()
    onCleanup(() => {
      observer.disconnect()
      window.removeEventListener('resize', position)
      clearPosition()
    })
  },
  { flush: 'post' }
)

function detach() {
  if (selected.value || inlineTarget.value) emit('dismissed')
  if (selected.value) editor.target.value = null
  inlineTarget.value = null
}
function openSidebar(target) {
  editor.target.value = target
  app.$bus.$emit('toggle-right-sidebar', true)
}
function toggle() {
  if (selected.value && !hasVisibleLabel.value) {
    detach()
    app.$bus.$emit('toggle-right-sidebar', false)
    return
  }
  if (selected.value) {
    editor.panel.value?.querySelector('.assistant-editor textarea')?.focus()
    return
  }
  if (inlineTarget.value) {
    detach()
    return
  }
  const chat = store.getters['assistant/currentChat']
  const saved = chat?.editorContext
  const target = saved?.target
  // Workspace-only drafts have no saved editor identity.
  const resume =
    saved?.action === props.action &&
    saved.location.workspace.id === workspace.value.id &&
    target.id &&
    Object.entries(target).every(
      ([key, value]) => props.parameters[key] === value
    )
  const previousTurns = resume
    ? store.getters['assistant/messages'].map((message) => ({
        text: message.content,
        own: message.role === 'human',
        actionGroupId: replyUndoGroup(message, store),
      }))
    : []
  const session = {
    close: detach,
    isCurrent: () => inlineTarget.value === session,
    get suggestions() {
      return props.suggestions
    },
    id,
    chatUuid: resume ? chat.id : uuid(),
    previousTurns,
    workspaceId: workspace.value.id,
    action: props.action,
    get inlineLabels() {
      return props.inlineLabels
    },
    get title() {
      return props.title || app.$i18n.t('kumaPrompt.' + props.action)
    },
    get label() {
      return props.label
    },
    get placeholder() {
      return (
        props.placeholder ||
        app.$i18n.t(`kumaPrompt.${props.action}Placeholder`)
      )
    },
    get blockedMessage() {
      return props.blockedMessage
    },
    get parameters() {
      return props.parameters
    },
    busy(value) {
      emit('active', value)
    },
    apply(result, undo = false) {
      emit('completed', result, undo)
    },
    focus() {
      trigger.value?.focus()
    },
    undoGroup: ref(previousTurns.at(-1)?.actionGroupId ?? null),
  }
  const host = trigger.value?.closest('[data-editor-prompt-host]')
  inlineContainer.value = host
  inlineTarget.value = session
  emit('opened')
}

watch(selected, (active, wasActive) => {
  if (wasActive && !active) detach()
})
function dismiss() {
  if (inlineTarget.value) inlineTarget.value.undoGroup.value = null
}
watch(
  () => available.value && isOverlayOpen(),
  (shown) => {
    if (!shown) detach()
  },
  { flush: 'sync' }
)
watch(() => workspace.value?.id, detach)
onMounted(() => {
  register?.(child)
})
onBeforeUnmount(() => {
  detach()
  unregister?.(child)
})
defineExpose({ dismiss })
</script>
