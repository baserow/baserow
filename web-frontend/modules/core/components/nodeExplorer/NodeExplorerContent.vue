<template>
  <div
    v-if="shouldShow"
    class="node-explorer-content"
    :class="{
      [`node-explorer-content--level-${depth}`]: true,
      'node-explorer-content--selected': isSelected,
    }"
  >
    <div
      class="node-explorer-content__content"
      :data-node-path="path"
      @click="handleClick(node)"
      @mouseenter="onNodeHover"
      @mouseleave="onNodeLeave"
    >
      <span v-if="depth > 0" class="node-explorer-content__icon">
        <i class="node-explorer-content__content-icon" :class="getIcon(node)" />
      </span>
      <span
        class="node-explorer-content__name"
        :class="{
          'node-explorer-content__name--with-value': valuePreview || hint,
        }"
        >{{ node.name }}</span
      >
      <span
        v-if="valuePreview"
        class="node-explorer-content__value"
        :class="{
          'node-explorer-content__value--muted': valuePreview.muted,
        }"
        :style="{
          '--node-explorer-content-value-length': valuePreviewLength,
        }"
        :title="previewText"
        >{{ previewText }}</span
      >
      <span v-else-if="hint" class="node-explorer-content__hint">
        <i class="iconoir-warning-triangle" />
        {{ hint }}
      </span>
      <span v-if="isSelected" class="node-explorer-content__selected-icon">
        <i class="iconoir-check-circle" />
      </span>
      <span
        v-else-if="showNodeSelector(node)"
        class="data-explorer-node__select-node"
        @click.stop="handleClick(node, true)"
      >
        {{ $t('dataExplorerNode.selectNode') }}
      </span>
      <NodeHelpTooltip
        v-if="hasHelp"
        ref="nodeHelpTooltip"
        :node="node"
        clickable-examples
        @example-click="onExampleClick"
        @mouseenter="onTooltipEnter"
        @mouseleave="onTooltipLeave"
      />
    </div>
    <div v-if="hasChildren && isOpen" class="node-explorer-content__children">
      <template v-if="node.type !== 'array'">
        <NodeExplorerContent
          v-for="child in node.nodes"
          :key="child.name"
          :node="child"
          :depth="depth + 1"
          :open-nodes="openNodes"
          :path="
            path
              ? `${path}.${child.identifier || child.name}`
              : child.identifier || child.name
          "
          :search-path="`${searchPath ? searchPath + '.' : ''}${
            child.identifier || child.name
          }`"
          :node-selected="nodeSelected"
          :allow-node-selection="allowNodeSelection"
          :get-value="getValue"
          :search="search"
          @click="$emit('click', $event)"
          @toggle="$emit('toggle', $event)"
          @example-click="$emit('example-click', $event)"
        />
      </template>
      <div v-else>
        <NodeExplorerContent
          v-for="subNode in arrayNodes"
          :key="subNode.identifier"
          :node="subNode"
          :depth="depth + 1"
          :open-nodes="openNodes"
          :node-selected="nodeSelected"
          :search="search"
          :path="`${path}.${subNode.identifier}`"
          :allow-node-selection="allowNodeSelection"
          :get-value="getValue"
          :search-path="`${searchPath}.__any__`"
          @click="$emit('click', $event)"
          @toggle="$emit('toggle', $event)"
          @example-click="$emit('example-click', $event)"
        />
        <button
          v-tooltip="$t('dataExplorerNode.showMore')"
          class="node-explorer-content__array-node-more"
          @click="count += nextIncrement"
        >
          {{ `[ ${count}...${nextCount - 1} ]` }}
        </button>
      </div>
    </div>
  </div>
</template>

<script>
import NodeHelpTooltip from '@baserow/modules/core/components/nodeExplorer/NodeHelpTooltip.vue'
import { getSamplePreview } from '@baserow/modules/core/utils/samplePreview'
export default {
  name: 'NodeExplorerContent',
  components: {
    NodeHelpTooltip,
  },
  inject: ['getFormulaMode'],
  props: {
    node: {
      type: Object,
      required: true,
    },
    openNodes: {
      type: Set,
      required: true,
    },
    path: {
      type: [String, null],
      required: false,
      default: null,
    },
    searchPath: {
      type: String,
      required: true,
    },
    nodeSelected: {
      type: String,
      required: false,
      default: null,
    },
    search: {
      type: String,
      required: false,
      default: null,
    },
    depth: {
      type: Number,
      required: false,
      default: 0,
    },
    allowNodeSelection: {
      type: String,
      required: false,
      default: 'none',
      validator: (value) =>
        ['none', 'all', 'array', 'object', 'value'].includes(value),
    },
    /**
     * Optional function returning the sample value held by the data node at
     * the given path, or `undefined` when none is known. When set, the value
     * is shown next to the node's name.
     */
    getValue: {
      type: Function,
      required: false,
      default: null,
    },
  },
  emits: ['click', 'toggle', 'example-click'],
  data() {
    return { count: 3, tooltipTimer: null, tooltipHideTimer: null }
  },
  computed: {
    /**
     * The width the value is guaranteed, in characters. A short value keeps
     * the room it needs and leaves the rest of the row to the name.
     */
    valuePreviewLength() {
      return Math.min(this.previewText.length + 1, 40)
    },
    hint() {
      return this.node.hint || (this.getValue && this.node.missingSampleHint)
    },
    previewText() {
      const value = this.valuePreview?.text || ''
      return this.node.sampleLabel
        ? `${this.node.sampleLabel} · ${value}`
        : value
    },
    hasChildren() {
      const children = this.node.nodes
      return children && children.length > 0
    },
    hasHelp() {
      return (
        (this.node.type === 'function' || this.node.type === 'operator') &&
        Boolean(this.node.examples?.length || this.node.description)
      )
    },
    sortedNodes() {
      if (this.hasChildren) {
        return [...this.node.nodes].sort((a, b) => a.order - b.order)
      } else {
        return []
      }
    },
    isOpen() {
      return (
        // It's open if we are the first level
        this.depth === 0 ||
        // if it's in open node
        this.openNodes.has(this.path) ||
        // or if the search path is in openNodes
        // The search path is the version with `__any__` instead of array indexes
        this.openNodes.has(this.searchPath)
      )
    },
    isSelected() {
      return this.nodeSelected === this.path
    },
    valuePreview() {
      if (!this.getValue || this.depth === 0 || !this.path) {
        return null
      }
      const preview = getSamplePreview(this.getValue(this.path))
      if (!preview) {
        return null
      }
      switch (preview.kind) {
        case 'empty':
          return { text: this.$t('dataExplorerNode.emptyValue'), muted: true }
        case 'items':
          return {
            text: this.$t(
              preview.loadedOnly
                ? 'dataExplorerNode.loadedItemCount'
                : 'dataExplorerNode.itemCount',
              { count: this.$n(preview.count) },
              preview.count
            ),
            muted: true,
          }
        case 'fields':
          return {
            text: this.$t(
              'dataExplorerNode.fieldCount',
              { count: preview.count },
              preview.count
            ),
            muted: true,
          }
        default:
          return { text: preview.text, muted: false }
      }
    },
    shouldShow() {
      if (!this.search) return true
      return this.openNodes.has(this.searchPath)
    },
    nextCount() {
      return this.count + 10 - ((this.count + 10) % 10)
    },
    nextIncrement() {
      return this.nextCount - this.count
    },
    arrayNodes() {
      if (this.node.type === 'array') {
        // In case of array node, we generate the nodes on demand
        const head = {
          nodes: this.node.nodes,
          identifier: '*',
          name: `[${this.$t('common.all')}]`,
        }
        return [
          head,
          ...[...Array(this.count).keys()].map((index) => ({
            nodes: this.node.nodes,
            identifier: `${index}`,
            name: `${index}`,
            type: this.node.node_type,
          })),
        ]
      }
      return []
    },
  },
  beforeUnmount() {
    if (this.tooltipTimer) {
      clearTimeout(this.tooltipTimer)
      this.tooltipTimer = null
    }
    this.cancelTooltipHide()
  },
  methods: {
    showNodeSelector(node) {
      if (this.depth === 0) {
        return false
      }
      // Value pickers expose the existing Select action on scalar fields only.
      if (this.allowNodeSelection === 'value') {
        return ['string', 'number', 'integer', 'boolean'].includes(node.type)
      }
      if (node.type !== 'array' && node.type !== 'object') {
        return false
      }
      if (this.getFormulaMode() === 'advanced') {
        return true
      }
      if (this.allowNodeSelection === 'all') {
        return true
      }
      return (
        (node.type === 'array' && this.allowNodeSelection === 'array') ||
        (node.type === 'object' && this.allowNodeSelection === 'object')
      )
    },
    handleClick(node, isNode) {
      if (this.depth < 1) {
        // We don't want to click on first level
        return
      }
      if (this.hasChildren && !isNode) {
        if (this.search === null && this.path) {
          this.$emit('toggle', this.path)
        }
      } else {
        this.$emit('click', { path: this.path, node })
      }
    },
    getIcon(node) {
      if (this.hasChildren) {
        return this.isOpen
          ? 'iconoir-nav-arrow-down'
          : 'iconoir-nav-arrow-right'
      }
      return node.icon
    },
    onNodeHover($event) {
      if (!this.hasHelp) {
        return
      }
      if (this.tooltipTimer) {
        clearTimeout(this.tooltipTimer)
      }
      this.cancelTooltipHide()
      this.tooltipTimer = setTimeout(() => {
        this.$refs.nodeHelpTooltip?.show(
          $event.target,
          'bottom',
          'right',
          5,
          10
        )
      }, 300)
    },
    onNodeLeave() {
      if (!this.hasHelp) {
        return
      }
      if (this.tooltipTimer) {
        clearTimeout(this.tooltipTimer)
        this.tooltipTimer = null
      }

      // Hide with a delay so the mouse can travel from the node row into the
      // tooltip; entering the tooltip cancels the pending hide.
      this.armTooltipHide()
    },
    onTooltipEnter() {
      this.cancelTooltipHide()
    },
    onExampleClick(example) {
      this.cancelTooltipHide()
      this.hideTooltip()
      this.$emit('example-click', example)
    },
    onTooltipLeave() {
      this.armTooltipHide()
    },
    armTooltipHide() {
      this.cancelTooltipHide()
      this.tooltipHideTimer = setTimeout(() => {
        this.tooltipHideTimer = null
        this.hideTooltip()
      }, 250)
    },
    cancelTooltipHide() {
      if (this.tooltipHideTimer) {
        clearTimeout(this.tooltipHideTimer)
        this.tooltipHideTimer = null
      }
    },
    hideTooltip() {
      if (this.$refs.nodeHelpTooltip) {
        this.$refs.nodeHelpTooltip.hide()
      }
    },
  },
}
</script>
