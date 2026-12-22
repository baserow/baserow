<template>
  <RowFieldControl
    v-slot="{ controlAttrs, invalid }"
    :label="field.name"
    :error="visibleError"
  >
    <RichTextEditor
      ref="input"
      v-model="richCopy"
      :editor-attributes="{
        role: 'textbox',
        'aria-multiline': 'true',
        ...controlAttrs,
      }"
      class="form-input field-rich-text"
      :class="{
        'form-input--error': invalid,
        active: editing,
      }"
      :disabled="readOnly"
      :editable="!readOnly"
      :enable-rich-text-formatting="true"
      :enable-images="enableImages"
      :mentionable-users="mentionableUsers"
      :allow-identity-suggestions="false"
      :menu-container="getMenuContainer"
      :scrollable-area-element="getScrollableAreaElement"
      :clipboard-markdown-resolver="resolveClipboardMarkdown"
      :upload-file="
        readOnly || !allowImageUpload || !enableImages ? null : uploadUserFile
      "
      @focus="select()"
      @blur="unselect()"
      @upload-settled="saveSettledUpload()"
    ></RichTextEditor>
  </RowFieldControl>
</template>

<script>
import RowFieldControl from '@baserow/modules/database/components/row/RowFieldControl'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor.vue'
import UserFileService from '@baserow/modules/core/services/userFile'
import { stripImageUrls } from '@baserow/modules/core/editor/richTextImageUtils'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import rowEditFieldInput from '@baserow/modules/database/mixins/rowEditFieldInput'
import { getRichTextClipboardContent } from '@baserow/modules/database/utils/clipboard'

export default {
  components: { RowFieldControl, RichTextEditor },
  mixins: [rowEditField, rowEditFieldInput],
  props: {
    allowImageUpload: {
      type: Boolean,
      required: false,
      default: true,
    },
    enableMentions: {
      type: Boolean,
      default: true,
    },
    enableImages: {
      type: Boolean,
      default: true,
    },
  },
  data() {
    return {
      // local copy of the value storing the JSON representation of the rich text editor
      richCopy: '',
    }
  },
  computed: {
    workspace() {
      return this.$store.getters['workspace/get'](this.workspaceId)
    },
    mentionableUsers() {
      return this.enableMentions && this.workspace
        ? this.$store.getters['workspace/getCollaborators'](this.workspace.id)
        : null
    },
  },
  watch: {
    value: {
      handler(value) {
        // A value of the field's previous type would be taken for JSON content.
        this.richCopy = typeof value === 'string' ? value : ''
      },
      immediate: true,
    },
  },
  methods: {
    resolveClipboardMarkdown: getRichTextClipboardContent,
    async uploadUserFile(file) {
      return await UserFileService(this.$client).uploadFile(file)
    },
    getError() {
      // The editor replaces the initial Markdown with JSON on each edit.
      // Validate the same Markdown without image URLs as the backend.
      const markdown =
        typeof this.richCopy === 'string'
          ? this.richCopy
          : this.$refs.input?.serializeToMarkdown()
      return this.getValidationError(stripImageUrls(markdown))
    },
    unselect() {
      this.$super(rowEditFieldInput).unselect()
      this.editing = false
    },
    saveSettledUpload() {
      // While editing, the blur saves it; after the blur, nothing else would.
      if (!this.editing && this.isValid()) {
        this.save()
      }
    },
    getMenuContainer() {
      // Body-level so floating-ui's fixed strategy anchors to the viewport, not a modal ancestor.
      return document.body
    },
    getScrollableAreaElement() {
      return this.$el?.closest('.modal__box-content') ?? null
    },
    beforeSave() {
      // No ref (modal teardown) or an unchanged value means nothing to reserialize.
      if (!this.$refs.input?.isDirty()) {
        return this.value
      }
      return this.$refs.input.serializeToMarkdown()
    },
  },
}
</script>
