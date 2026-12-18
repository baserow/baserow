<template>
  <div ref="scroll" class="docs-page">
    <div class="docs-page__body">
      <input
        class="docs-page__title"
        :value="page.title"
        :readonly="readOnly"
        :placeholder="$t('docsPageEditor.untitled')"
        @change="$emit('rename', $event.target.value)"
        @keydown.enter.prevent="focusContent"
      />
      <div v-if="loading" class="loading"></div>
      <EditorContent v-else class="docs-page__content" :editor="editor" />
      <RichTextEditorBubbleMenu
        v-if="editor && !readOnly"
        :editor="editor"
        :visible="!tableMenuOpen && !blockSelected"
        :scroll-target="scrollElement"
      />
      <DocsTableMenu v-if="editor && !readOnly" :editor="editor" />
      <DocsTableHandles
        v-if="editor && !readOnly"
        :editor="editor"
        @menu-open="tableMenuOpen = $event"
      />
    </div>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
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
import { notifyIf } from '@baserow/modules/core/utils/error'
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
const sync = new DocsPageSync($client, props.page.id)
sync.onError = (error) => notifyIf(error, 'docs')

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
  try {
    await sync.load()
  } catch (error) {
    notifyIf(error, 'docs')
  }
  editor.value = new DocsEditor({
    editable: !props.readOnly,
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
  editor.value?.destroy()
  sync.destroy()
})
</script>
