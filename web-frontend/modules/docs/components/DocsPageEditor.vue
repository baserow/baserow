<template>
  <div ref="scroll" class="docs-page">
    <div class="docs-page__body">
      <textarea
        ref="title"
        class="docs-page__title"
        rows="1"
        :value="page.title"
        :readonly="readOnly"
        :placeholder="$t('docsPageEditor.untitled')"
        :aria-label="$t('docsPageEditor.titleLabel')"
        @input="fitTitle"
        @change="$emit('rename', $event.target.value.replace(/\s*\n\s*/g, ' '))"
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
        <div v-if="saveError" class="docs-page__error" role="alert">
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
          :visible="!tableMenuOpen && !blockSelected"
          :scroll-target="scrollElement"
        />
        <DocsTableMenu :editor="editor" />
        <DocsTableHandles
          :editor="editor"
          @menu-open="tableMenuOpen = $event"
        />
      </div>
    </div>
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
import { EditorContent } from '@tiptap/vue-3'
import { Collaboration } from '@tiptap/extension-collaboration'
import { TableKit } from '@tiptap/extension-table'
import { Placeholder } from '@tiptap/extension-placeholder'
import { Dropcursor } from '@tiptap/extension-dropcursor'
import { Gapcursor } from '@tiptap/extension-gapcursor'
import { NodeSelection, Selection } from '@tiptap/pm/state'

import { createRichTextContentExtensions } from '@baserow/modules/core/editor/richTextExtensions'
import RichTextEditorBubbleMenu from '@baserow/modules/core/components/editor/RichTextEditorBubbleMenu'
import { createMention } from '@baserow/modules/core/editor/mention'
import suggestion from '@baserow/modules/core/editor/suggestion'
import { getSelectableCollaborators } from '@baserow/modules/core/utils/collaborator'
import { DocsPageSync } from '@baserow/modules/docs/utils/pageSync'
import { createSlashCommands } from '@baserow/modules/docs/editor/slashCommands'
import { DatabaseView } from '@baserow/modules/docs/editor/databaseView'
import { DocsEditor } from '@baserow/modules/docs/editor/docsEditor'
import DocsTableMenu from '@baserow/modules/docs/components/DocsTableMenu'
import DocsTableHandles from '@baserow/modules/docs/components/DocsTableHandles'

const props = defineProps({
  page: { type: Object, required: true },
  workspaceId: { type: Number, required: true },
  readOnly: { type: Boolean, default: false },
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
// A whole block, such as a database view, is selected. Text formatting does
// not apply to it, so the formatting menu stays hidden.
const blockSelected = ref(false)
const editor = shallowRef(null)
const title = ref(null)
const loadFailed = ref(false)
// Why the backend refused an edit. Later edits build on the refused one, so
// the page stops taking edits until it's reloaded, rather than losing them
// without a word.
const saveError = ref(null)
const editable = computed(() => !props.readOnly && !saveError.value)
const sync = new DocsPageSync($client, props.page.id)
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
  editor.value?.setEditable(false)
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

onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  scrollElement.value = scroll.value
  fitTitle()
  // The title wraps again when the page gets narrower, like a rotated phone.
  titleResize = new ResizeObserver(() => fitTitle())
  titleResize.observe(scroll.value)
  try {
    await sync.load()
  } catch {
    // An empty editor would save over the real content, so none is shown.
    loadFailed.value = true
    loading.value = false
    return
  }
  editor.value = new DocsEditor({
    editable: !props.readOnly,
    editorProps: {
      attributes: { 'aria-label': $i18n.t('docsPageEditor.contentLabel') },
    },
    extensions: [
      ...createRichTextContentExtensions({ openLinksOnClick: props.readOnly }),
      Dropcursor,
      Gapcursor,
      TableKit.configure({ table: { resizable: true } }),
      Placeholder.configure({
        placeholder: $i18n.t('docsPageEditor.placeholder'),
      }),
      createSlashCommands($i18n),
      DatabaseView.configure({ workspaceId: props.workspaceId }),
      // Typing @ tags a workspace member, who the backend then notifies.
      createMention({
        loggedUserId: $store.getters['auth/getUserId'],
        users: getMembers,
        suggestion: suggestion({
          users: () => getSelectableCollaborators(getMembers(), false),
        }),
      }),
      // Replaces the editor's own history: undo only reverts your own edits.
      Collaboration.configure({ document: sync.doc }),
    ],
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
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', onBeforeUnload)
  titleResize?.disconnect()
  editor.value?.destroy()
  sync.destroy()
})
</script>
