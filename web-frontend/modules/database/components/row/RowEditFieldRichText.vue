<template>
  <div class="control__elements">
    <RichTextEditor
      ref="input"
      v-model="richCopy"
      :editor-attributes="editorAttributes()"
      class="form-input field-rich-text"
      :class="{
        'form-input--error': touched && !isValid(),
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

    <div v-show="touched && !isValid()" :id="errorId" class="error">
      {{ getError() }}
    </div>
  </div>
</template>

<script>
import { useRowFieldControl } from '@baserow/modules/database/composables/useRowField'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor.vue'
import UserFileService from '@baserow/modules/core/services/userFile'
import { stripImageUrls } from '@baserow/modules/core/editor/richTextImageUtils'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import rowEditFieldInput from '@baserow/modules/database/mixins/rowEditFieldInput'
import { getRichTextClipboardContent } from '@baserow/modules/database/utils/clipboard'

export default {
  components: { RichTextEditor },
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
  setup: useRowFieldControl,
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
    editorAttributes() {
      return {
        role: 'textbox',
        'aria-multiline': 'true',
        ...this.fieldAttrs(this.touched && !this.isValid()),
      }
    },
    resolveClipboardMarkdown: getRichTextClipboardContent,
    async uploadUserFile(file) {
      return await UserFileService(this.$client).uploadFile(file)
    },
    getError() {
      // The backend strips resolved image URLs before checking max_length, so
      // measure the same string or a valid value is rejected.
      return this.getValidationError(
        stripImageUrls(this.$refs.input?.serializeToMarkdown())
      )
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
