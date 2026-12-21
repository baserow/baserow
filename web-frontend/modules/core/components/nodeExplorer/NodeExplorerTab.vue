<template>
  <div class="node-explorer-tab">
    <SelectSearch
      v-if="!hierarchyNode.empty"
      ref="search"
      :value="modelValue"
      :placeholder="$t('action.search')"
      @input="$emit('update:modelValue', $event)"
      @clear="$emit('reset-search')"
    />
    <div
      ref="viewport"
      class="node-explorer-tab__scrollable"
      @scroll="onScroll"
    >
      <div v-if="emptyResults" class="node-explorer__content--empty">
        <span>{{ $t('nodeExplorer.noResults') }}</span>
        <Button
          size="small"
          tag="a"
          type="secondary"
          @click.stop="$emit('reset-search')"
        >
          {{ $t('nodeExplorer.resetSearch') }}
        </Button>
      </div>
      <div
        v-else-if="hierarchyNode.empty"
        class="node-explorer__content--empty"
      >
        <span>{{ hierarchyNode.emptyText }}</span>
      </div>
      <div
        v-else
        class="node-explorer__content"
        :class="{ 'node-explorer__content--windowed': windowed }"
        :style="contentStyle"
      >
        <template v-for="row in visibleRows" :key="row.key">
          <button
            v-if="row.more"
            v-tooltip="$t('dataExplorerNode.showMore')"
            class="node-explorer-content__array-node-more"
            :style="rowStyle(row)"
            @click="indexCounts.set(row.path, row.more)"
          >
            {{ `[ ${row.count}...${row.more - 1} ]` }}
          </button>
          <NodeExplorerRestrictedRow
            v-else-if="row.node.restriction"
            :item="row.node.restriction"
            :style="rowStyle(row)"
            @action="runAction"
          />
          <NodeExplorerContent
            v-else
            :node="row.node"
            :depth="row.depth"
            :path="row.path"
            :is-open="row.isOpen"
            :style="rowStyle(row)"
            :node-selected="nodeSelected"
            :search="debouncedSearch"
            :allow-node-selection="allowNodeSelection"
            :get-value="hierarchyNode.getValue"
            @click="$emit('node-selected', $event)"
            @toggle="$emit('toggle', $event)"
            @example-click="$emit('example-click', $event)"
          />
        </template>
      </div>
    </div>
  </div>
</template>

<script>
import {
  buildExplorerTree,
  visibleExplorerRows,
  scrollWindow,
  ROW_HEIGHT,
  GROUP_GAP,
  MAX_SCROLL_HEIGHT,
} from '@baserow/modules/core/utils/nodeExplorerLayout'
import { dimensionMixin } from '@baserow/modules/core/mixins/dimensions'
import SelectSearch from '@baserow/modules/core/components/SelectSearch'
import NodeExplorerRestrictedRow from '@baserow/modules/core/components/nodeExplorer/NodeExplorerRestrictedRow'
import NodeExplorerContent from '@baserow/modules/core/components/nodeExplorer/NodeExplorerContent'

const OVERSCAN = 8

export default {
  name: 'NodeExplorerTab',
  components: {
    SelectSearch,
    NodeExplorerContent,
    NodeExplorerRestrictedRow,
  },
  mixins: [dimensionMixin],
  inject: { hideFormulaExplorer: { default: null } },
  props: {
    hierarchyNode: {
      type: Object,
      required: true,
    },
    modelValue: {
      type: String,
      required: false,
      default: null,
    },
    debouncedSearch: {
      type: String,
      required: false,
      default: null,
    },
    emptyResults: {
      type: Boolean,
      required: true,
    },
    openNodes: {
      type: Set,
      required: true,
    },
    nodeSelected: {
      type: String,
      required: false,
      default: null,
    },
    allowNodeSelection: {
      type: String,
      required: true,
      validator: (value) =>
        ['none', 'all', 'array', 'object', 'value'].includes(value),
    },
  },
  emits: [
    'node-selected',
    'example-click',
    'reset-search',
    'toggle',
    'update:modelValue',
  ],
  data() {
    return {
      indexCounts: new Map(),
      scroll: { top: 0, offset: 0 },
    }
  },
  computed: {
    tree() {
      return buildExplorerTree({
        nodes: this.hierarchyNode.nodes,
        openNodes: this.openNodes,
        searching: !!this.debouncedSearch,
        indexCounts: this.indexCounts,
        allLabel: this.$t('common.all'),
      })
    },
    windowed() {
      return (
        this.hierarchyNode.type === 'data' &&
        this.tree.height > 100 * ROW_HEIGHT
      )
    },
    contentHeight() {
      return Math.min(this.tree.height, MAX_SCROLL_HEIGHT)
    },
    visibleRows() {
      const top = this.scroll.top + this.scroll.offset
      const start = this.windowed ? top - OVERSCAN * ROW_HEIGHT : 0
      const end = this.windowed
        ? top + this.dimensions.height + OVERSCAN * ROW_HEIGHT
        : Infinity
      return visibleExplorerRows(this.tree, start, end)
    },
    contentStyle() {
      return {
        '--node-explorer-row-height': `${ROW_HEIGHT}px`,
        '--node-explorer-group-gap': `${GROUP_GAP}px`,
        height: this.windowed ? `${this.contentHeight}px` : undefined,
      }
    },
  },
  watch: {
    'tree.height'(height) {
      this.scroll.offset = Math.min(
        this.scroll.offset,
        height - this.contentHeight
      )
    },
    debouncedSearch() {
      this.scroll = { top: 0, offset: 0 }
      this.$refs.viewport.scrollTop = 0
    },
  },
  mounted() {
    this.dimensions.targetElement = this.$refs.viewport
  },
  methods: {
    runAction(action) {
      this.hideFormulaExplorer?.()
      action.run()
    },
    focusSearch() {
      if (!this.$refs.search) return false
      this.$refs.search.focus()
      return true
    },
    onScroll() {
      const viewport = this.$refs.viewport
      const top = viewport.scrollTop
      if (top === this.scroll.top) return
      this.scroll = scrollWindow(
        this.tree.height,
        viewport.clientHeight || this.dimensions.height,
        this.scroll,
        top
      )
      if (this.scroll.top !== top) viewport.scrollTop = this.scroll.top
    },
    // Mount the requested row (or its closest available parent) before
    // NodeExplorer scrolls it into view and starts the highlight animation.
    scrollToOffscreenPath(paths) {
      if (!this.windowed) {
        return false
      }
      const target = this.tree.rows.findLast(
        (row) => row.node && paths.includes(row.path)
      )
      if (!target || this.visibleRows.includes(target)) {
        return false
      }
      const viewport = this.$refs.viewport
      const previous = this.scroll.top + this.scroll.offset
      const offset = Math.min(target.top, this.tree.height - this.contentHeight)
      viewport.scrollTop = target.top - offset
      this.scroll = { top: viewport.scrollTop, offset }
      return this.scroll.top + offset !== previous
    },
    rowStyle(row) {
      return {
        '--node-explorer-depth': row.depth,
        top: this.windowed ? `${row.top - this.scroll.offset}px` : undefined,
      }
    },
  },
}
</script>
