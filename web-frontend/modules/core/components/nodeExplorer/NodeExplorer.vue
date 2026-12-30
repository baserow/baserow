<template>
  <div class="node-explorer">
    <div ref="wrapper" :aria-busy="loading">
      <div
        v-if="loading"
        class="context--loading"
        :class="{ 'node-explorer__refresh': showTree }"
      >
        <div class="loading" />
      </div>
      <template v-if="showTree">
        <Tabs
          v-if="filteredNodesHierarchy.length > 1"
          :selected-index="activeTabIndex"
          content-no-padding
          rounded
          full-height
          @update:selected-index="resetSearch"
        >
          <Tab
            v-for="hierarchyNode in filteredNodesHierarchy"
            :key="hierarchyNode.name"
            :title="hierarchyNode.name"
          >
            <NodeExplorerTab
              ref="tab"
              v-model="search"
              :hierarchy-node="hierarchyNode"
              :empty-results="emptyResults"
              :open-nodes="openNodes"
              :node-selected="nodeSelected"
              :debounced-search="debouncedSearch"
              :allow-node-selection="allowNodeSelection"
              @reset-search="resetSearch"
              @node-selected="$emit('node-selected', $event)"
              @example-click="$emit('example-click', $event)"
              @toggle="toggleNode"
            />
          </Tab>
        </Tabs>
        <template v-else-if="filteredNodesHierarchy.length === 1">
          <NodeExplorerTab
            ref="tab"
            v-model="search"
            :hierarchy-node="filteredNodesHierarchy[0]"
            :empty-results="emptyResults"
            :open-nodes="openNodes"
            :node-selected="nodeSelected"
            :debounced-search="debouncedSearch"
            :allow-node-selection="allowNodeSelection"
            @reset-search="resetSearch"
            @node-selected="$emit('node-selected', $event)"
            @example-click="$emit('example-click', $event)"
            @toggle="toggleNode"
          />
        </template>
        <div v-else class="node-explorer__content--empty" role="status">
          {{ $t('nodeExplorer.noDataAvailable') }}
        </div>
      </template>
    </div>
  </div>
</template>

<script>
import NodeExplorerTab from '@baserow/modules/core/components/nodeExplorer/NodeExplorerTab'

import _ from 'lodash'
import { BASEROW_FORMULA_MODES } from '@baserow/modules/core/formula/constants'

export default {
  name: 'NodeExplorer',
  components: {
    NodeExplorerTab,
  },
  provide() {
    return {
      getFormulaMode: () => this.mode,
    }
  },
  props: {
    mode: {
      type: String,
      required: false,
      default: 'advanced',
      validator: (value) => BASEROW_FORMULA_MODES.includes(value),
    },
    nodeSelected: {
      type: String,
      required: false,
      default: null,
    },
    /**
     * A formula node to reveal: its tab is opened and the explorer scrolls to
     * it. Either `{ type: 'function', name }`, `{ type: 'operator', name }`
     * with the operator symbol as name, or `{ type: 'data', path }`.
     */
    revealNode: {
      type: Object,
      required: false,
      default: null,
    },
    loading: {
      type: Boolean,
      required: false,
      default: false,
    },
    nodesHierarchy: {
      type: Array,
      required: false,
      default: () => [],
    },
    allowNodeSelection: {
      type: String,
      required: false,
      default: 'none',
      validator: (value) =>
        ['none', 'all', 'array', 'object', 'value'].includes(value),
    },
  },
  emits: [
    'view-change',
    'node-selected',
    'node-toggled',
    'node-unselected',
    'example-click',
  ],
  data() {
    return {
      // Keep the mounted tree and its navigation state during a refresh.
      hasLoaded: !this.loading,
      activeTabIndex: 0,
      search: null,
      debounceSearch: null,
      debouncedSearch: null,
      // A map of open node paths
      openNodes: new Set(),
      // Set when the search is cleared to reveal a node, so that clearing it
      // doesn't unselect the data node being revealed.
      skipSearchUnselect: false,
    }
  },
  computed: {
    showTree() {
      return (
        !this.loading ||
        (this.hasLoaded && this.filteredNodesHierarchy.length > 0)
      )
    },
    filteredNodesHierarchy() {
      if (this.mode === 'simple') {
        return this.nodesHierarchy.filter(
          (hierarchyNode) => hierarchyNode.type === 'data'
        )
      }
      return this.nodesHierarchy
    },
    view() {
      return this.search?.trim()
        ? 'search'
        : this.filteredNodesHierarchy[this.activeTabIndex]?.type
    },
    isSearching() {
      return Boolean(this.debouncedSearch)
    },
    emptyResults() {
      return this.isSearching && this.openNodes.size === 0
    },
    matchingPaths() {
      if (!this.isSearching) {
        return new Set()
      } else {
        // Get the nodes from the current tab
        const currentTab = this.filteredNodesHierarchy[this.activeTabIndex]
        if (!currentTab || !currentTab.nodes) {
          return new Set()
        }
        return this.matchesSearch(currentTab.nodes, this.debouncedSearch)
      }
    },
  },
  watch: {
    view: {
      immediate: true,
      handler(view) {
        this.$emit('view-change', view)
      },
    },
    loading(value) {
      if (!value) {
        this.hasLoaded = true
      }
    },
    mode(newMode, oldMode) {
      if (newMode !== oldMode) {
        this.activeTabIndex = 0
        this.resetSearch()
      }
    },
    /**
     * Debounces the actual search to prevent perf issues
     */
    search(newSearch) {
      if (this.skipSearchUnselect) {
        this.skipSearchUnselect = false
      } else {
        this.$emit('node-unselected')
      }
      clearTimeout(this.debounceSearch)
      this.debounceSearch = setTimeout(() => {
        this.debouncedSearch = newSearch?.trim().toLowerCase() || null
      }, 300)
    },
    matchingPaths(value) {
      this.openNodes = value
    },
    nodeSelected: {
      handler(path) {
        if (path) {
          this.debouncedSearch = null
          this.toggleNode(path, true)
        }
      },
      immediate: true,
    },
    revealNode: {
      handler(target) {
        if (target) {
          this.reveal(target)
        }
      },
      immediate: true,
    },
  },
  mounted() {
    this.onShow()
  },
  beforeUnmount() {
    clearTimeout(this.debounceSearch)
  },
  methods: {
    activeTab() {
      // Only the active tab is mounted. A ref inside v-for is an array.
      return Array.isArray(this.$refs.tab) ? this.$refs.tab[0] : this.$refs.tab
    },
    focusSearch() {
      return this.activeTab()?.focusSearch()
    },
    resetSearch(newTabIndex) {
      this.search = null
      this.debouncedSearch = null
      this.openNodes = new Set()
      if (typeof newTabIndex === 'number') {
        this.activeTabIndex = newTabIndex
      }
    },
    onShow() {
      this.search = null
      this.openNodes = new Set()
    },
    /**
     * Given a dotted path, returns a list of prefixes and the given path.
     * @param {String} path the path we want the ancestors for.
     */
    getPathAndParents(path) {
      return _.toPath(path).map((item, index, pathParts) =>
        pathParts.slice(0, index + 1).join('.')
      )
    },
    /**
     * Collect matching paths and their parents in one Set per search.
     */
    matchesSearch(nodes, search, parentPath = [], matches = new Set()) {
      for (const node of nodes || []) {
        const path = [...parentPath, node.identifier || node.name]
        if (node.nodes && node.type === 'array') {
          // A schema match applies to both [All] and individual indexes.
          path.push('__any__')
        }
        if (node.name.trim().toLowerCase().includes(search)) {
          for (const key of this.getPathAndParents(path.join('.'))) {
            matches.add(key)
          }
        }
        if (node.nodes?.length) {
          this.matchesSearch(node.nodes, search, path, matches)
        }
      }
      return matches
    },
    /**
     * Toggles a node state
     * @param {string} path to open/close.
     * @param {Boolean} forceOpen if we want to open the node anyway.
     */
    toggleNode(path, forceOpen = false) {
      const shouldOpenNode = forceOpen || !this.openNodes.has(path)

      if (shouldOpenNode) {
        // Open all parents as well
        this.openNodes = new Set([
          ...this.openNodes,
          ...this.getPathAndParents(path),
        ])
      } else {
        const newOpenNodes = new Set(this.openNodes)
        newOpenNodes.delete(path)
        this.openNodes = newOpenNodes
      }

      this.$emit('node-toggled')
    },
    /**
     * Finds the tab and the path of the node to reveal in the explorer.
     * @param {Object} target the node to reveal, see the `revealNode` prop.
     * @returns {Object|null} the `{ tabIndex, path }`, or null if the explorer
     *   doesn't have the node.
     */
    findRevealLocation(target) {
      const tabs = this.filteredNodesHierarchy
      const nodeKey = (node) => node.identifier || node.name

      if (target.type === 'data') {
        const [rootKey] = _.toPath(target.path)
        const tabIndex = tabs.findIndex(
          (tab) =>
            tab.type === 'data' &&
            (tab.nodes || []).some((node) => nodeKey(node) === rootKey)
        )
        return tabIndex === -1 ? null : { tabIndex, path: target.path }
      }

      const isMatch = (node) =>
        node.type === target.type &&
        !node.nodes &&
        (target.type === 'operator'
          ? node.signature?.operator === target.name
          : node.name.toLowerCase() === target.name.toLowerCase())

      const findPath = (nodes, parentPath = []) => {
        for (const node of nodes || []) {
          const nodePath = [...parentPath, nodeKey(node)]
          if (isMatch(node)) {
            return nodePath.join('.')
          }
          const subPath = findPath(node.nodes, nodePath)
          if (subPath) {
            return subPath
          }
        }
        return null
      }

      for (const [tabIndex, tab] of tabs.entries()) {
        if (tab.type === target.type) {
          const path = findPath(tab.nodes)
          if (path) {
            return { tabIndex, path }
          }
        }
      }
      return null
    },
    /**
     * Opens the tab of the given node, clears the search, expands the node's
     * parents and scrolls to it.
     * @param {Object} target the node to reveal, see the `revealNode` prop.
     */
    reveal(target) {
      const location = this.findRevealLocation(target)
      if (!location) {
        return
      }
      if (this.search) {
        this.skipSearchUnselect = true
      }
      this.resetSearch(location.tabIndex)
      // Switching tab resets the open nodes, so we expand them afterwards.
      this.$nextTick(() => {
        this.toggleNode(location.path, true)
        this.$nextTick(() => this.scrollToPath(location.path))
      })
    },
    /**
     * Scrolls to the row of the given path and briefly highlights it. The
     * explorer and its tab may not be rendered or visible yet when they were
     * just opened by the same click, so we retry for a few frames. After that
     * we fall back to the closest rendered parent, e.g. for an array item
     * beyond the ones shown.
     * @param {String} path the path of the node to scroll to.
     * @param {Number} retries how many more frames to wait for the row.
     */
    scrollToPath(path, retries = 10) {
      const paths = this.getPathAndParents(path).reverse()
      if (this.activeTab()?.scrollToOffscreenPath(paths)) {
        this.$nextTick(() => this.scrollToPath(path, retries))
        return
      }
      const rows = Array.from(
        this.$refs.wrapper?.querySelectorAll('[data-node-path]') || []
      )
      const row = paths
        .map((candidate) =>
          rows.find((row) => row.dataset.nodePath === candidate)
        )
        .find(Boolean)

      const isReady =
        row?.dataset.nodePath === path && row.getClientRects().length > 0
      if (!isReady && retries > 0) {
        requestAnimationFrame(() => this.scrollToPath(path, retries - 1))
        return
      }
      if (!row) {
        return
      }
      row.scrollIntoView({ block: 'nearest' })
      row.classList.remove('node-explorer-content__content--revealed')
      // Force a reflow so the highlight animation restarts on repeat reveals.
      void row.offsetWidth
      row.classList.add('node-explorer-content__content--revealed')
    },
  },
}
</script>
