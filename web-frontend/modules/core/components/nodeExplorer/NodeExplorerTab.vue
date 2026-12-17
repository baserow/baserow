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
      @scroll="scrollTop = $event.target.scrollTop"
    >
      <div
        v-if="emptyResults && restrictedMatches.length"
        class="node-explorer__content--empty"
      >
        {{ $t('nodeExplorer.noUsableResults', { query: debouncedSearch }) }}
      </div>
      <div v-else-if="emptyResults" class="node-explorer__content--empty">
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
        v-else-if="
          hierarchyNode.empty ||
          (hierarchyNode.restrictedItems && !hierarchyNode.nodes.length)
        "
        class="node-explorer__content--empty"
      >
        <span>{{
          hierarchyNode.emptyText || $t('nodeExplorer.noDataAvailable')
        }}</span>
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
      <div
        v-if="restrictedMatches.length"
        class="node-explorer-tab__unavailable"
      >
        <strong>{{ $t('nodeExplorer.unavailableMatches') }}</strong>
        <ul>
          <li v-for="item in restrictedMatches" :key="item.key">
            <i class="iconoir-lock" aria-hidden="true" />
            <div>
              <strong>{{ item.name }}</strong> · {{ item.providerName }}
              <div>{{ item.explanation }}</div>
              <ButtonText
                v-if="item.action"
                size="small"
                button-type="button"
                @click="runAction(item.action)"
              >
                {{ item.action.label }}
              </ButtonText>
            </div>
          </li>
        </ul>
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
      scrollTop: 0,
    }
  },
  computed: {
    restrictedMatches() {
      if (!this.debouncedSearch) return []
      return (this.hierarchyNode.restrictedItems || []).filter((item) =>
        item.name.toLowerCase().includes(this.debouncedSearch)
      )
    },
    // Flatten open branches, keeping values out of the layout. Searching an
    // array opens all its indexes, which share the same matching descendants.
    tree() {
      const tree = { rows: [], height: 0 }
      const { openNodes, debouncedSearch, indexCounts } = this
      const branches = new Map()
      // Preserve individually expanded index batches. Only their ancestors
      // need a custom layout instead of the default shared branch.
      const expanded = new Set()
      if (debouncedSearch) {
        for (const path of indexCounts.keys()) {
          for (
            let i = path.indexOf('.');
            i !== -1;
            i = path.indexOf('.', i + 1)
          ) {
            expanded.add(path.slice(0, i))
          }
        }
      }

      const visit = (list, node, path, searchPath, depth, isIndex = false) => {
        if (debouncedSearch && !openNodes.has(searchPath)) return
        const isOpen =
          depth === 0 || openNodes.has(path) || openNodes.has(searchPath)
        const row = { key: path, node, path, depth, isOpen, top: list.height }
        list.rows.push(row)
        list.height += ROW_HEIGHT
        if (!isOpen || !node.nodes?.length) return

        if (node.type !== 'array') {
          const share =
            isIndex && debouncedSearch && (list !== tree || !expanded.has(path))
          if (share && branches.has(searchPath)) {
            row.branch = branches.get(searchPath)
            list.height += row.branch.height
            return
          }
          const children = share ? { rows: [], height: 0 } : list
          for (const child of node.nodes) {
            const key = child.identifier || child.name
            visit(
              children,
              child,
              share ? key : `${path}.${key}`,
              `${searchPath}.${key}`,
              depth + 1
            )
          }
          if (share) {
            branches.set(searchPath, children)
            row.branch = children
            list.height += children.height
          }
          return
        }

        const count = list === tree ? (indexCounts.get(path) ?? 3) : 3
        const indexedPath = `${searchPath}.__any__`
        for (let i = -1; i < count; i++) {
          const identifier = i === -1 ? '*' : String(i)
          const index = {
            nodes: node.nodes,
            identifier,
            name: i === -1 ? `[${this.$t('common.all')}]` : identifier,
            type: i === -1 ? undefined : node.node_type,
          }
          visit(
            list,
            index,
            `${path}.${identifier}`,
            indexedPath,
            depth + 1,
            true
          )
        }
        list.rows.push({
          key: `more:${path}`,
          path,
          count,
          more: count + 10 - (count % 10),
          depth: depth + 1,
          top: list.height,
        })
        list.height += ROW_HEIGHT
      }

      for (const root of this.hierarchyNode.nodes || []) {
        const path = root.identifier || root.name
        const before = tree.height
        visit(tree, root, path, path, 0)
        if (tree.height !== before) tree.height += GROUP_GAP
      }
      return tree
    },
    windowed() {
      return (
        this.hierarchyNode.type === 'data' &&
        this.tree.height > 100 * ROW_HEIGHT
      )
    },
    visibleRows() {
      const start = this.windowed ? this.scrollTop - OVERSCAN * ROW_HEIGHT : 0
      const end = this.windowed
        ? this.scrollTop + this.dimensions.height + OVERSCAN * ROW_HEIGHT
        : Infinity
      const visible = []
      // A branch stores relative paths and offsets. Skip whole ranges before
      // constructing concrete paths for just the indexes in the viewport.
      const collect = (rows, prefix = '', offset = 0) => {
        const first = _.sortedIndexBy(rows, { top: start - offset }, 'top')
        for (let i = Math.max(0, first - 1); i < rows.length; i++) {
          const row = rows[i]
          const top = offset + row.top
          if (top >= end) break
          const path = prefix + row.path
          if (top >= start) {
            visible.push(
              prefix ? { ...row, key: prefix + row.key, path, top } : row
            )
          }
          if (row.branch && top + ROW_HEIGHT + row.branch.height > start) {
            collect(row.branch.rows, path + '.', top + ROW_HEIGHT)
          }
        }
      }
      collect(this.tree.rows)
      return visible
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
    runAction(action) {
      this.hideFormulaExplorer?.()
      action.run()
    },
    focusSearch() {
      if (!this.$refs.search) return false
      this.$refs.search.focus()
      return true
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
