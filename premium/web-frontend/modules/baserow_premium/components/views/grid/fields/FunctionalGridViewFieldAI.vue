<template>
  <div v-if="shouldShowGenerateButton" class="grid-view__cell">
    <div v-tooltip="fieldError" class="grid-field-button">
      <Button
        size="tiny"
        type="secondary"
        :loading="generating"
        :disabled="!modelAvailable || fieldHasError"
        :icon="isDeactivatedFunctional ? 'iconoir-lock' : ''"
      >
        <i18n-t
          scope="global"
          keypath="functionalGridViewFieldAI.generate"
          tag="span"
        />
      </Button>
    </div>
  </div>
  <component
    :is="functionalOutputFieldComponent"
    v-else
    :workspace-id="workspaceId"
    :field="field"
    :value="value"
    :state="state"
    :read-only="readOnly"
    v-bind="richTextProps"
  />
</template>

<script>
import gridFieldAI from '@baserow_premium/mixins/gridFieldAI'
import { AIFieldType } from '@baserow_premium/fieldTypes'

export default {
  name: 'FunctionalGridViewFieldAI',
  mixins: [gridFieldAI],
  props: {
    row: {
      type: Object,
      required: true,
    },
    field: {
      type: Object,
      required: true,
    },
    value: {
      type: null,
      default: null,
    },
    state: {
      type: Object,
      required: true,
    },
    workspaceId: {
      type: [Number, String],
      required: true,
    },
    readOnly: {
      type: Boolean,
      default: false,
    },
    storePrefix: {
      type: String,
      default: '',
    },
  },
  computed: {
    shouldShowGenerateButton() {
      return (
        (!this.value || this.generating) && !this.readOnly && this.canGenerate
      )
    },
    functionalOutputFieldComponent() {
      return this.$registry
        .get('aiFieldOutputType', this.field.ai_output_type)
        .getBaserowFieldType()
        .getFunctionalGridViewFieldComponent(this.field)
    },
    richTextProps() {
      return this.$registry
        .get('field', this.field.type)
        .hasRichTextOutput(this.field)
        ? { enableMentions: false, enableImages: false }
        : {}
    },
    isDeactivatedFunctional() {
      return this.$registry
        .get('field', AIFieldType.getType())
        .isDeactivated(this.workspaceId)
    },
  },
}
</script>
