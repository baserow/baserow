<template>
  <NodeViewWrapper
    as="span"
    class="postgresql-query-value"
    :class="{
      'postgresql-query-value--selected':
        selected || selectedValueKey === node.attrs.key,
      'postgresql-query-value--empty': !label,
      'postgresql-query-value--error': valuesInText.has(node.attrs.key),
    }"
    :title="label"
    contenteditable="false"
    @click="selectValue(node.attrs.key)"
  >
    <i class="postgresql-query-value__icon iconoir-sigma-function"></i>
    <span class="postgresql-query-value__label">{{
      label || $t('postgresqlQueryEditor.emptyValue')
    }}</span>
  </NodeViewWrapper>
</template>

<script>
import { NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'
import { getFormulaLabel } from '@baserow/modules/integrations/core/formulaText'

/**
 * A value of a PostgreSQL query in its editor: a chip showing its formula. It's
 * edited below the editor when clicked.
 */
export default {
  name: 'PostgreSQLQueryValueChip',
  components: { NodeViewWrapper },
  inject: {
    queryValues: { default: () => ({}) },
    valuesInText: { default: () => new Set() },
    selectedValue: { default: null },
    selectValue: { default: () => () => {} },
    // What the formulas can read, provided by the application, e.g. by the
    // data source form of the builder.
    formulaData: { default: null },
  },
  props: nodeViewProps,
  computed: {
    selectedValueKey() {
      return this.selectedValue
    },
    formula() {
      return this.queryValues?.[this.node.attrs.key] || null
    },
    /**
     * The formula as its input shows it, with each piece of data by the names
     * of its last two steps, like "Parameters › id".
     */
    label() {
      return getFormulaLabel(
        { $registry: this.$registry },
        this.formula,
        this.formulaData?.getPathLabel
      )
    },
  },
}
</script>
