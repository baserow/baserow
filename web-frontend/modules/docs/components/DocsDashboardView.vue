<template>
  <NodeViewWrapper
    class="docs-dashboard-view"
    :class="{ 'docs-dashboard-view--selected': selected }"
    contenteditable="false"
  >
    <div v-if="!node.attrs.dashboardId" class="docs-dashboard-view__picker">
      <div class="docs-dashboard-view__title">
        <i class="iconoir-dashboard-speed"></i>
        {{ $t('docsDashboardView.choose') }}
      </div>
      <div v-if="!editable" class="docs-dashboard-view__empty">
        {{ $t('docsDashboardView.notChosen') }}
      </div>
      <div
        v-else-if="!dashboardItems.length"
        class="docs-dashboard-view__empty"
      >
        {{ $t('docsDashboardView.noDashboards') }}
      </div>
      <template v-else>
        <Button
          ref="opener"
          type="secondary"
          icon="iconoir-dashboard-speed"
          append-icon="iconoir-nav-arrow-down"
          class="docs-dashboard-view__choose"
          :active="menuOpen"
          @click="toggleMenu"
        >
          {{ $t('docsDashboardView.chooseButton') }}
        </Button>
        <Context
          ref="menuContext"
          class="docs-dashboard-view__menu"
          max-height-if-outside-viewport
          :horizontal-viewport-margin="8"
          @shown="menuOpen = true"
          @hidden="menuOpen = false"
          @keydown.tab="onMenuTab"
        >
          <MenuList
            ref="menuList"
            :items="dashboardItems"
            searchable
            :search-placeholder="$t('docsDashboardView.search')"
            :empty-text="$t('docsDashboardView.noneFound')"
            @select="choose"
            @close="closeMenu"
          />
        </Context>
      </template>
    </div>
    <template v-else>
      <div class="docs-dashboard-view__header">
        <i class="docs-dashboard-view__icon iconoir-dashboard-speed"></i>
        <span class="docs-dashboard-view__name">
          {{ dashboard?.name ?? $t('docsDashboardView.unknown') }}
        </span>
        <Button
          v-if="dashboard"
          type="secondary"
          size="small"
          append-icon="iconoir-arrow-up-right"
          class="docs-dashboard-view__open"
          :to="{
            name: 'dashboard-application',
            params: { dashboardId: node.attrs.dashboardId },
          }"
        >
          {{ $t('docsDashboardView.open') }}
        </Button>
      </div>
      <div v-if="failed" class="docs-dashboard-view__empty">
        {{ $t('docsDashboardView.unavailable') }}
      </div>
      <div v-else-if="isEmpty && !loading" class="docs-dashboard-view__empty">
        {{ $t('docsDashboardView.noWidgets') }}
      </div>
      <div v-else class="docs-dashboard-view__board">
        <DashboardWidgetGridLoading v-if="loading" />
        <WidgetBoard
          v-else
          :dashboard="dashboard"
          :store-prefix="storePrefix"
        />
      </div>
    </template>
  </NodeViewWrapper>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useNuxtApp } from '#imports'
import { NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'
import Button from '@baserow/modules/core/components/Button'
import Context from '@baserow/modules/core/components/Context'
import MenuList from '@baserow/modules/core/components/MenuList'
import dashboardApplicationStore from '@baserow/modules/dashboard/store/dashboardApplication'
import WidgetBoard from '@baserow/modules/dashboard/components/WidgetBoard'
import DashboardWidgetGridLoading from '@baserow/modules/dashboard/components/DashboardWidgetGridLoading'
import { dashboardStorePrefixes } from '@baserow/modules/dashboard/realtime'
import {
  focusAfterBlock,
  useBlockMenu,
  useEditable,
} from '@baserow/modules/docs/utils/blocks'

const props = defineProps(nodeViewProps)

const { $store, $realtime } = useNuxtApp()

// Each block keeps its dashboard in a store of its own, so several blocks, and
// the dashboard page itself, don't replace each other's widgets.
const moduleName = `docsDashboard${++blockCount}`
const storePrefix = `${moduleName}/`
$store.registerModule(moduleName, {
  namespaced: true,
  modules: { dashboardApplication: dashboardApplicationStore },
})
// Changes others make to the dashboard come in through its realtime events.
dashboardStorePrefixes.add(storePrefix)
// Resetting first ends the requests still running for the old store; they
// would otherwise wait on it forever.
onBeforeUnmount(() => {
  dashboardStorePrefixes.delete(storePrefix)
  $store.commit(`${storePrefix}dashboardApplication/RESET`)
  $store.unregisterModule(moduleName)
})

const editable = useEditable(props.editor)

const {
  opener,
  context: menuContext,
  list: menuList,
  isOpen: menuOpen,
  toggle: toggleMenu,
  close: closeMenu,
  onTab: onMenuTab,
} = useBlockMenu()

const dashboards = computed(() => {
  const workspace = $store.getters['workspace/get'](
    props.extension.options.workspaceId
  )
  if (!workspace) return []
  return $store.getters['application/getAllOfWorkspace'](workspace).filter(
    (application) => application.type === 'dashboard'
  )
})

const dashboardItems = computed(() =>
  dashboards.value.map((dashboard) => ({
    id: dashboard.id,
    label: dashboard.name,
    icon: 'iconoir-dashboard-speed',
    dashboard,
  }))
)

const dashboard = computed(() =>
  dashboards.value.find((d) => d.id === Number(props.node.attrs.dashboardId))
)

const loading = ref(false)
const failed = ref(false)
const isEmpty = computed(
  () => $store.getters[`${storePrefix}dashboardApplication/isEmpty`]
)

function choose(item) {
  closeMenu()
  props.updateAttributes({ dashboardId: item.dashboard.id })
  // The button that had the focus is gone.
  focusAfterBlock(props.editor, props.getPos())
}

async function load() {
  failed.value = false
  if (!dashboard.value) {
    failed.value = !!props.node.attrs.dashboardId
    return
  }
  loading.value = true
  try {
    // Read-only: the widgets are edited on the dashboard itself.
    await $store.dispatch(`${storePrefix}dashboardApplication/fetchInitial`, {
      dashboardId: dashboard.value.id,
      forEditing: false,
    })
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

watch(() => dashboard.value?.id, load, { immediate: true })

// The dashboard whose realtime events the block listens to.
let listeningTo = null
function listenTo(id) {
  if (listeningTo) stopListening($realtime, listeningTo)
  listeningTo = id ?? null
  if (listeningTo) listen($realtime, listeningTo)
}
watch(() => dashboard.value?.id, listenTo, { immediate: true })
onBeforeUnmount(() => listenTo(null))
</script>

<script>
// Numbers the store module of each block.
let blockCount = 0

// How many blocks show each dashboard; they share its realtime subscription.
const listeners = new Map()

function listen(realtime, dashboardId) {
  const count = listeners.get(dashboardId) ?? 0
  if (count === 0)
    realtime.subscribe('dashboard', { dashboard_id: dashboardId })
  listeners.set(dashboardId, count + 1)
}

function stopListening(realtime, dashboardId) {
  const count = listeners.get(dashboardId) ?? 0
  if (count <= 1) {
    listeners.delete(dashboardId)
    realtime.unsubscribe('dashboard', { dashboard_id: dashboardId })
  } else {
    listeners.set(dashboardId, count - 1)
  }
}
</script>
