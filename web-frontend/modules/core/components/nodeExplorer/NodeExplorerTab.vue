<template>
  <div class="node-explorer-tab">
    <SelectSearch
      v-if="!hierarchyNode.empty"
      :value="modelValue"
      :placeholder="$t('action.search')"
      @input="$emit('update:modelValue', $event)"
      @clear="$emit('reset-search')"
    />
    <div
      ref="viewport"
      class="node-explorer-tab__scrollable"
      @scroll="scrollTop = $event.target.scrollTop"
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
import _ from 'lodash'
import { dimensionMixin } from '@baserow/modules/core/mixins/dimensions'
import SelectSearch from '@baserow/modules/core/components/SelectSearch'
import NodeExplorerContent from '@baserow/modules/core/components/nodeExplorer/NodeExplorerContent'

const ROW_HEIGHT = 24
const GROUP_GAP = 8
const OVERSCAN = 8

export default {
  name: 'NodeExplorerTab',
  components: {
    SelectSearch,
    NodeExplorerContent,
  },
  mixins: [dimensionMixin],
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
      scrollTop: 0,
    }
  },
  computed: {
    // Flatten only open branches. Keep values out of the list so scrolling
    // and sample updates never have to rebuild the tree.
    tree() {
      const rows = []
      let height = 0
      const { openNodes, debouncedSearch, indexCounts } = this

      const visit = (node, path, searchPath, depth) => {
        if (debouncedSearch && !openNodes.has(searchPath)) {
          return
        }
        const isOpen =
          depth === 0 || openNodes.has(path) || openNodes.has(searchPath)
        rows.push({ key: path, node, path, depth, isOpen, top: height })
        height += ROW_HEIGHT
        if (!isOpen || !node.nodes?.length) {
          return
        }

        if (node.type !== 'array') {
          for (const child of node.nodes) {
            const key = child.identifier || child.name
            visit(child, `${path}.${key}`, `${searchPath}.${key}`, depth + 1)
          }
          return
        }

        // All and individual indexes share a single searchable schema.
        const count = indexCounts.get(path) ?? 3
        const indexedPath = `${searchPath}.__any__`
        const all = {
          nodes: node.nodes,
          identifier: '*',
          name: `[${this.$t('common.all')}]`,
        }
        visit(all, `${path}.*`, indexedPath, depth + 1)
        for (let i = 0; i < count; i++) {
          const index = {
            nodes: node.nodes,
            identifier: String(i),
            name: String(i),
            type: node.node_type,
          }
          visit(index, `${path}.${i}`, indexedPath, depth + 1)
        }
        rows.push({
          key: `more:${path}`,
          path,
          count,
          more: count + 10 - (count % 10),
          depth: depth + 1,
          top: height,
        })
        height += ROW_HEIGHT
      }

      for (const root of this.hierarchyNode.nodes || []) {
        const path = root.identifier || root.name
        const before = rows.length
        visit(root, path, path, 0)
        if (rows.length !== before) {
          height += GROUP_GAP
        }
      }
      return { rows, height }
    },
    windowed() {
      return this.hierarchyNode.type === 'data' && this.tree.rows.length > 100
    },
    visibleRows() {
      const { rows } = this.tree
      if (!this.windowed) {
        return rows
      }
      const first = _.sortedIndexBy(rows, { top: this.scrollTop }, 'top')
      const count = Math.ceil(this.dimensions.height / ROW_HEIGHT)
      return rows.slice(Math.max(first - OVERSCAN, 0), first + count + OVERSCAN)
    },
    contentStyle() {
      return {
        '--node-explorer-row-height': `${ROW_HEIGHT}px`,
        '--node-explorer-group-gap': `${GROUP_GAP}px`,
        height: this.windowed ? `${this.tree.height}px` : undefined,
      }
    },
  },
  watch: {
    debouncedSearch() {
      this.scrollTop = 0
      this.$refs.viewport.scrollTop = 0
    },
  },
  mounted() {
    this.dimensions.targetElement = this.$refs.viewport
  },
  methods: {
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
      viewport.scrollTop = target.top
      const previous = this.scrollTop
      this.scrollTop = viewport.scrollTop
      return this.scrollTop !== previous
    },
    rowStyle(row) {
      return {
        '--node-explorer-depth': row.depth,
        top: this.windowed ? `${row.top}px` : undefined,
      }
    },
  },
}
</script>
