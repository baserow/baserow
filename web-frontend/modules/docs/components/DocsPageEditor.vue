<template>
  <div class="docs-page-layout">
    <div ref="scroll" class="docs-page">
      <div class="docs-page__body">
        <DocsPagePresence :others="presenceOthers" />
        <div class="docs-page__toolbar">
          <div v-if="status" class="docs-page__status" role="status">
            {{ status }}
          </div>
          <button
            v-if="!loading && !loadFailed"
            v-tooltip="$t('docsComments.title')"
            type="button"
            class="docs-page__comments-toggle"
            :class="{ 'docs-page__comments-toggle--active': commentsOpen }"
            :aria-label="$t('docsComments.title')"
            :aria-pressed="commentsOpen"
            @click="commentsOpen = !commentsOpen"
          >
            <i class="iconoir-chat-bubble-empty"></i>
            <span v-if="openThreadCount">{{ openThreadCount }}</span>
          </button>
        </div>
        <textarea
          ref="title"
          class="docs-page__title"
          rows="1"
          :value="page.title"
          :readonly="!editable"
          :placeholder="$t('docsPageEditor.untitled')"
          :aria-label="$t('docsPageEditor.titleLabel')"
          @input="fitTitle"
          @change="
            $emit('rename', $event.target.value.replace(/\s*\n\s*/g, ' '))
          "
          @keydown.enter.prevent="focusContent"
        />
        <div v-if="loading" class="loading"></div>
        <div v-else-if="loadFailed" class="docs-page__error">
          {{ $t('docsPageEditor.loadFailed') }}
          <Button type="secondary" @click="reload">
            {{ $t('docsPageEditor.reload') }}
          </Button>
        </div>
        <template v-else>
          <div v-if="unknownBlocks" class="docs-page__error" role="alert">
            {{ $t('docsPageEditor.unknownBlocks') }}
            <Button type="secondary" @click="reload">
              {{ $t('docsPageEditor.reload') }}
            </Button>
          </div>
          <div v-else-if="saveError" class="docs-page__error" role="alert">
            {{ $t('docsPageEditor.saveFailed', { reason: saveError }) }}
            <Button type="secondary" @click="reload">
              {{ $t('docsPageEditor.reload') }}
            </Button>
          </div>
          <EditorContent class="docs-page__content" :editor="editor" />
        </template>
        <!-- One wrapper, because the bubble menus move their own elements, which
      leaves Vue without a place to toggle them when a save is refused. -->
        <div v-if="editor && editable">
          <RichTextEditorBubbleMenu
            :editor="editor"
            :visible="!tableMenuOpen && !blockMenuOpen && !blockSelected"
            :scroll-target="scrollElement"
          >
            <DocsColorMenu :editor="editor" />
            <DocsCommentButton v-if="canComment" @comment="startComment" />
          </RichTextEditorBubbleMenu>
          <DocsTableMenu :editor="editor" :workspace-id="workspaceId" />
          <DocsBlockHandle
            :editor="editor"
            @menu-open="blockMenuOpen = $event"
          />
          <DocsTableHandles
            :editor="editor"
            @menu-open="tableMenuOpen = $event"
          />
        </div>
        <!-- Its own wrapper for the same reason, as role changes toggle it. -->
        <div v-if="editor && !editable && canComment">
          <DocsCommentBubble :editor="editor" @comment="startComment" />
        </div>
      </div>
    </div>
    <DocsCommentsPanel
      v-if="commentsOpen"
      :comments="comments"
      :workspace-id="workspaceId"
      :can-comment="canComment"
      @close="closeComments"
    />
  </div>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch,
} from 'vue'
import { useNuxtApp } from '#imports'
import { useRoute } from 'vue-router'
import { EditorContent } from '@tiptap/vue-3'
import { Collaboration } from '@tiptap/extension-collaboration'
import { TableKit } from '@tiptap/extension-table'
import { Placeholder } from '@tiptap/extension-placeholder'
import { Dropcursor } from '@tiptap/extension-dropcursor'
import { Gapcursor } from '@tiptap/extension-gapcursor'
import { TrailingNode } from '@tiptap/extensions'
import { getSchema } from '@tiptap/core'
import * as Y from 'yjs'
import { NodeSelection, Selection } from '@tiptap/pm/state'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import RichTextEditorBubbleMenu from '@baserow/modules/core/components/editor/RichTextEditorBubbleMenu'
import { createMention } from '@baserow/modules/core/editor/mention'
import suggestion from '@baserow/modules/core/editor/suggestion'
import { getSelectableCollaborators } from '@baserow/modules/core/utils/collaborator'
import { DocsPageSync } from '@baserow/modules/docs/utils/pageSync'
import { createSlashCommands } from '@baserow/modules/docs/editor/slashCommands'
import { DatabaseView } from '@baserow/modules/docs/editor/databaseView'
import { DashboardView } from '@baserow/modules/docs/editor/dashboardView'
import { DocsImageNode } from '@baserow/modules/docs/editor/docsImage'
import {
  PageLinkNode,
  getDocsPages,
} from '@baserow/modules/docs/editor/pageLink'
import { DocsTaskItem } from '@baserow/modules/docs/editor/taskItem'
import { DocsEditor } from '@baserow/modules/docs/editor/docsEditor'
import DocsTableMenu from '@baserow/modules/docs/components/DocsTableMenu'
import DocsTableHandles from '@baserow/modules/docs/components/DocsTableHandles'
import DocsBlockHandle from '@baserow/modules/docs/components/DocsBlockHandle'
import DocsColorMenu from '@baserow/modules/docs/components/DocsColorMenu'
import { Callout } from '@baserow/modules/docs/editor/callout'
import { DocsCodeBlock } from '@baserow/modules/docs/editor/codeBlock'
import {
  TextBackground,
  TextColor,
} from '@baserow/modules/docs/editor/textColor'
import {
  Toggle,
  ToggleContent,
  ToggleSummary,
} from '@baserow/modules/docs/editor/toggle'
import DocsPagePresence from '@baserow/modules/docs/components/DocsPagePresence'
import { useDocsPresence } from '@baserow/modules/docs/utils/presence'
import { useDocsComments } from '@baserow/modules/docs/utils/comments'
import DocsCommentsPanel from '@baserow/modules/docs/components/DocsCommentsPanel'
import DocsCommentButton from '@baserow/modules/docs/components/DocsCommentButton'
import DocsCommentBubble from '@baserow/modules/docs/components/DocsCommentBubble'

const props = defineProps({
  page: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  readOnly: { type: Boolean, default: false },
  canComment: { type: Boolean, default: false },
})
defineEmits(['rename'])

const { $client, $i18n, $store } = useNuxtApp()
// Read on every use, so members who join or leave show up right away.
const getMembers = () =>
  $store.getters['workspace/getCollaborators'](props.workspaceId) ?? []
const scroll = ref(null)
const scrollElement = ref(null)
const loading = ref(true)
const tableMenuOpen = ref(false)
const blockMenuOpen = ref(false)
// A whole block, such as a database view, is selected. Text formatting does
// not apply to it, so the formatting menu stays hidden.
const blockSelected = ref(false)
const editor = shallowRef(null)
// Who else is on the page, and where their cursors are.
const { others: presenceOthers, extension: presenceExtension } =
  useDocsPresence({ page: props.page, editor })
const title = ref(null)
const comments = useDocsComments({
  page: props.page,
  editor,
  onComment: () => props.canComment && startComment(),
})
const route = useRoute()
// A link to a comment, like from a notification, opens it.
const commentsOpen = ref(Boolean(route.query.comment))
const openThreadCount = computed(
  () => comments.threads.value.filter((thread) => !thread.resolved).length
)

// Opens the thread a link points at, like one in a notification. The page can
// already be open when the link is followed, so it's checked again then.
async function openLinkedComment() {
  const linked = parseInt(route.query.comment)
  if (Number.isNaN(linked)) return
  if (!comments.threads.value.some((thread) => thread.id === linked)) {
    // Started after the threads were loaded, and missed while offline.
    await comments.load()
  }
  if (comments.threads.value.some((thread) => thread.id === linked)) {
    commentsOpen.value = true
    comments.open(linked)
  }
}
watch(
  () => route.query.comment,
  () => {
    if (!loading.value) openLinkedComment()
  }
)

// Comments on the selected text. Returns whether text was selected.
function startComment() {
  const started = comments.startThread()
  if (started) {
    commentsOpen.value = true
    // The text stays selected while the comment is written; its formatting
    // menu would sit over the page.
    const e = editor.value
    e.view.dispatch(e.state.tr.setMeta('inlineBubbleMenu', 'hide'))
  }
  return started
}

function closeComments() {
  commentsOpen.value = false
  comments.cancelDraft()
  comments.activeId.value = null
}

const loadFailed = ref(false)
// Why the backend refused an edit. Later edits build on the refused one, so
// the page stops taking edits until it's reloaded, rather than losing them
// without a word.
const saveError = ref(null)
// The page has blocks this version doesn't know. The editor would drop them,
// so it only shows the page, and never sends that to everyone else.
const unknownBlocks = ref(false)
const editable = computed(
  () => !props.readOnly && !saveError.value && !unknownBlocks.value
)
const sync = new DocsPageSync($client, props.page.id, props.page.docs_id)
// Someone whose role changes while the page is open can edit, or stops
// editing, right away instead of having every save refused. Synchronous, so
// nothing is sent once unknown blocks are found.
watch(
  () => props.readOnly || unknownBlocks.value,
  (readOnly) => {
    sync.readOnly = readOnly
  },
  { immediate: true, flush: 'sync' }
)
watch(editable, (value) => editor.value?.setEditable(value), { flush: 'sync' })
const unsaved = ref(false)
// Shown once something was typed, so opening a page says nothing.
const edited = ref(false)
const online = ref(true)
sync.onChange = () => {
  unsaved.value = sync.hasUnsavedChanges
  edited.value ||= unsaved.value
}
const status = computed(() => {
  if (!editable.value) return null
  if (!online.value) return $i18n.t('docsPageEditor.offline')
  if (unsaved.value) return $i18n.t('docsPageEditor.saving')
  return edited.value ? $i18n.t('docsPageEditor.saved') : null
})
function updateOnline() {
  online.value = navigator.onLine
  // Sends what was typed offline now, instead of at the next retry.
  if (online.value) sync.flush()
}
sync.onError = (error) => {
  // Both the request size limit and the page size limit mean the edit is too
  // large, like a huge paste.
  const tooLarge = [
    'ERROR_DOCS_PAGE_CONTENT_TOO_LARGE',
    'ERROR_REQUEST_BODY_VALIDATION',
  ].includes(error.response?.data?.error)
  saveError.value = $i18n.t(
    tooLarge
      ? 'docsPageEditor.saveTooLarge'
      : 'docsPageEditor.saveFailedUnknown'
  )
}

// Fetches the saved page again, dropping edits the backend refused.
function reload() {
  sync.discard()
  window.location.reload()
}

let titleResize = null
// The title wraps like a heading, so long titles stay readable.
function fitTitle() {
  const el = title.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${el.scrollHeight}px`
}
watch(
  () => props.page.title,
  () => nextTick(fitTitle)
)

// Edits wait a moment to be sent together, which a closing tab doesn't give
// them, so they're sent at once in a request that outlives the tab.
function onLeave(event) {
  if (event.type === 'pagehide' || document.visibilityState === 'hidden') {
    sync.flushBeforeLeaving()
  }
}

// Whether the document has elements the editor's schema doesn't know, which
// it would remove from the document when it shows it.
// Text with a formatting it doesn't know, like a newer colour, would even be
// removed as a whole.
function hasUnknownElements(fragment, schema) {
  return fragment
    .toArray()
    .some((child) =>
      child instanceof Y.XmlElement
        ? !schema.nodes[child.nodeName] || hasUnknownElements(child, schema)
        : child instanceof Y.XmlText && hasUnknownMarks(child, schema)
    )
}

function hasUnknownMarks(text, schema) {
  return text.toDelta().some(({ attributes }) =>
    Object.keys(attributes ?? {}).some(
      // Overlapping marks of one type get a `--hash` suffix (y-tiptap).
      (name) => !schema.marks[name.replace(/--[a-zA-Z0-9+/=]{8}$/, '')]
    )
  )
}

function stopOnUnknownContent() {
  if (unknownBlocks.value) return
  // Two people deleting the last two paragraphs at the same time leave none.
  // That's reported too, and nobody can type until there's a paragraph again.
  const content = sync.doc.getXmlFragment('default')
  if (content.length === 0) {
    content.insert(0, [new Y.XmlElement('paragraph')])
    return
  }
  unknownBlocks.value = true
}

// Asks before closing the tab while edits are still being saved.
function onBeforeUnload(event) {
  if (sync.hasUnsavedChanges) {
    event.preventDefault()
    event.returnValue = ''
  }
}

// Moves the cursor to the start of the page right away. Tiptap's own focus
// command waits a frame, so the first keys typed after Enter went to the title.
function focusContent() {
  if (!editor.value) return
  const { state, view } = editor.value
  view.dispatch(state.tr.setSelection(Selection.atStart(state.doc)))
  view.focus()
}

// Set when the page closes, which can happen while it's still loading, like
// when clicking quickly through pages.
let unmounted = false

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  window.addEventListener('pagehide', onLeave)
  document.addEventListener('visibilitychange', onLeave)
  window.addEventListener('online', updateOnline)
  window.addEventListener('offline', updateOnline)
  online.value = navigator.onLine
  scrollElement.value = scroll.value
  fitTitle()
  // The title wraps again when the page gets narrower, like a rotated phone.
  titleResize = new ResizeObserver(() => fitTitle())
  titleResize.observe(scroll.value)
  const commentsLoaded = comments.load()
  try {
    await sync.load()
  } catch {
    // An empty editor would save over the real content, so none is shown.
    loadFailed.value = true
    loading.value = false
    return
  }
  if (unmounted) return
  const extensions = [
    ...createRichTextContentExtensions({
      openLinksOnClick: props.readOnly,
      autolink: true,
    }).filter(
      (extension) => !['codeBlock', 'taskItem'].includes(extension.name)
    ),
    DocsTaskItem,
    // The same `codeBlock` node, with highlighting and a language picker.
    DocsCodeBlock,
    Callout,
    Toggle,
    ToggleSummary,
    ToggleContent,
    TextColor,
    TextBackground,
    Dropcursor,
    Gapcursor,
    // Keeps a paragraph after a last table or block, to type below it.
    TrailingNode,
    TableKit.configure({ table: { resizable: true } }),
    Placeholder.configure({
      placeholder: $i18n.t('docsPageEditor.placeholder'),
    }),
    createSlashCommands($i18n),
    DatabaseView.configure({ workspaceId: props.workspaceId }),
    DashboardView.configure({ workspaceId: props.workspaceId }),
    DocsImageNode.configure({
      client: $client,
      store: $store,
      i18n: $i18n,
      getImageUrl: (name) => sync.imageUrls[name],
    }),
    // Typing [[ links another page of these docs.
    PageLinkNode.configure({
      i18n: $i18n,
      getPages: () => getDocsPages($store, props.page.docs_id),
    }),
    presenceExtension,
    comments.extension,
    // Typing @ tags a workspace member, who the backend then notifies.
    createMention({
      loggedUserId: $store.getters['auth/getUserId'],
      users: getMembers,
      suggestion: suggestion({
        users: () => getSelectableCollaborators(getMembers(), false),
      }),
    }),
    // Replaces the editor's own history: undo only reverts your own edits.
    // Content from a newer version that this one can't show is skipped
    // instead of deleted, and the page stops taking edits, so nothing removes
    // it for everyone. This covers blocks, formatting and embeds that arrive
    // while the page is open.
    Collaboration.configure({
      document: sync.doc,
      ySyncOptions: { onInvalidContent: stopOnUnknownContent },
    }),
  ]
  // Checked before the editor opens too, so nothing it adds on open, like the
  // trailing paragraph, is sent for a page it can't fully show.
  if (
    hasUnknownElements(
      sync.doc.getXmlFragment('default'),
      getSchema(extensions)
    )
  ) {
    stopOnUnknownContent()
  }
  editor.value = new DocsEditor({
    editable: editable.value,
    editorProps: {
      attributes: { 'aria-label': $i18n.t('docsPageEditor.contentLabel') },
    },
    extensions,
  })
  editor.value.on('selectionUpdate', async ({ editor: e }) => {
    blockSelected.value = e.state.selection instanceof NodeSelection
    // The menu already decided to show for this selection, so hide it now.
    if (blockSelected.value) {
      await nextTick()
      e.view.dispatch(e.state.tr.setMeta('inlineBubbleMenu', 'hide'))
    }
  })
  loading.value = false
  await commentsLoaded
  if (unmounted) return
  await openLinkedComment()
  // A page just added from the sidebar starts with its title.
  const { state } = window.history
  if (state?.focusDocsTitle) {
    // Only once, not again when the page is reloaded.
    window.history.replaceState({ ...state, focusDocsTitle: false }, '')
    if (editable.value) {
      title.value.focus()
      title.value.select()
    }
  }
})

onBeforeUnmount(() => {
  unmounted = true
  window.removeEventListener('beforeunload', onBeforeUnload)
  window.removeEventListener('pagehide', onLeave)
  document.removeEventListener('visibilitychange', onLeave)
  window.removeEventListener('online', updateOnline)
  window.removeEventListener('offline', updateOnline)
  titleResize?.disconnect()
  editor.value?.destroy()
  sync.destroy()
})
</script>
