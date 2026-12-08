<template>
  <div
    class="node-history__header"
    :style="depth > 0 ? { marginLeft: '24px' } : {}"
  >
    <Expandable v-if="hasChildren" toggle-on-click>
      <template #header="{ expanded }">
        <div class="node-history__header-row">
          <div class="node-history__header-icon">
            <i v-if="nodeIconClass" :class="nodeIconClass"></i>
            <img v-else :alt="nodeType.name" :src="nodeType.image" />
          </div>
          <div class="node-history__header-info">
            <div>
              <div
                class="node-history__header-info-type"
                :class="{
                  'node-history__header-info-type-error': status === 'error',
                }"
              >
                {{ nodeTypeLabel }}
              </div>
            </div>

            <span v-if="passLabel" class="node-history__header-info-pass">{{
              passLabel
            }}</span>

            <span v-if="retryLabel" class="node-history__header-info-pass">{{
              retryLabel
            }}</span>

            <div>
              <Icon
                :icon="
                  expanded
                    ? 'iconoir-nav-arrow-down'
                    : 'iconoir-nav-arrow-right'
                "
                type="secondary"
              />
            </div>
          </div>

          <div class="node-history__spacer"></div>

          <Badge rounded :color="statusBadgeColor" size="small">
            {{ statusLabel }}
          </Badge>
        </div>
      </template>
      <template #default>
        <Expandable
          v-for="group in childNodeHistoriesByIteration"
          :key="group.iteration"
          toggle-on-click
        >
          <template #header="{ expanded }">
            <div
              class="node-history__header-row"
              :style="{ marginLeft: 48 + 'px' }"
            >
              <div class="node-history__header-info">
                <span
                  class="node-history__header-info-type"
                  :class="{
                    'node-history__header-info-type-error':
                      iterationHasError(group),
                  }"
                >
                  {{
                    $t('historySidePanel.runNumber', { n: group.iteration + 1 })
                  }}
                </span>
              </div>
              <div>
                <Icon
                  :icon="
                    expanded
                      ? 'iconoir-nav-arrow-down'
                      : 'iconoir-nav-arrow-right'
                  "
                  type="secondary"
                />
              </div>
            </div>
          </template>
          <template #default>
            <div class="node-history__nested-scroll">
              <div class="node-history__nested-scroll-inner">
                <NodeHistory
                  v-for="nh in group.histories"
                  :key="nh.id"
                  :workflow-history-id="workflowHistoryId"
                  :node-history="nh"
                  :child-node-histories-by-parent="childNodeHistoriesByParent"
                  :error-descendant-node-ids="errorDescendantNodeIds"
                  :pass-info-by-history-id="passInfoByHistoryId"
                  :depth="depth + 1"
                />
              </div>
            </div>
          </template>
        </Expandable>
      </template>
    </Expandable>

    <div v-else class="node-history__header-row">
      <div class="node-history__header-icon">
        <i v-if="nodeIconClass" :class="nodeIconClass"></i>
        <img v-else :alt="nodeType.name" :src="nodeType.image" />
      </div>
      <div class="node-history__header-info">
        <div
          class="node-history__header-info-type"
          :class="{
            'node-history__header-info-type-error': status === 'error',
          }"
        >
          {{ nodeTypeLabel }}
        </div>

        <span v-if="passLabel" class="node-history__header-info-pass">{{
          passLabel
        }}</span>

        <span v-if="retryLabel" class="node-history__header-info-pass">{{
          retryLabel
        }}</span>

        <span
          v-if="waitingUntilLabel"
          class="node-history__header-info-pass"
          :title="waitingUntilTitle"
          >{{ waitingUntilLabel }}</span
        >

        <div v-if="hasResult" class="node-history__header-show-result">
          <a
            ref="nodeResultButtonContextToggle"
            role="button"
            :title="$t('workflowNode.nodeOptions')"
            @click="openNodeResultButtonContext()"
          >
            <i class="baserow-icon-more-vertical"></i>
          </a>
        </div>
      </div>

      <div class="node-history__spacer"></div>

      <Badge rounded :color="statusBadgeColor" size="small">
        {{ statusLabel }}
      </Badge>
    </div>

    <div v-if="showMessage" class="node-history__error">
      <div class="node-history__error-info">
        {{ errorMessage }}
      </div>

      <Expandable toggle-on-click>
        <template #header="{ expanded }">
          <div class="node-history__error-expand">
            <div class="node-history__error-expand-label">
              {{
                expanded
                  ? $t('historySidePanel.errorHideDetails')
                  : $t('historySidePanel.errorShowDetails')
              }}
            </div>

            <div>
              <Icon
                :icon="
                  expanded
                    ? 'iconoir-nav-arrow-down'
                    : 'iconoir-nav-arrow-right'
                "
                type="secondary"
              />
            </div>
          </div>
        </template>
        <template #default>
          <div class="node-history__error-expanded">
            {{ errorMessage }}
          </div>
        </template>
      </Expandable>
    </div>

    <Context v-if="!hasChildren" ref="nodeResultButtonContext">
      <Button
        ref="nodeResultContextToggle"
        type="secondary"
        full-width
        :loading="fetchingResult"
        icon="iconoir-code-brackets node-history__show-result-button-icon"
        @click="showNodeResultModal"
      >
        {{ $t('historySidePanel.showResult') }}
      </Button>
    </Context>

    <SampleDataModal
      v-if="!hasChildren"
      ref="nodeResultModal"
      :sample-data="resolvedSampleData"
      :title="nodeTypeLabel"
      :subtitle="$t('simulateDispatch.sampleDataModalSubTitle')"
    />
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useStore } from 'vuex'

import moment from '@baserow/modules/core/moment'
import SampleDataModal from '@baserow/modules/core/components/SampleDataModal'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { getUserTimeZone } from '@baserow/modules/core/utils/date'

const app = useNuxtApp()
const store = useStore()

const props = defineProps({
  workflowHistoryId: {
    type: Number,
    required: true,
  },
  nodeHistory: {
    type: Object,
    required: true,
  },
  childNodeHistoriesByParent: {
    type: Object,
    default: () => ({}),
  },
  errorDescendantNodeIds: {
    type: Set,
    default: () => new Set(),
  },
  passInfoByHistoryId: {
    type: Object,
    default: () => ({}),
  },
  depth: {
    type: Number,
    default: 0,
  },
})

const nodeResultButtonContext = ref(null)
const nodeResultButtonContextToggle = ref(null)
const nodeResultModal = ref(null)
const fetchingResult = ref(false)
const resolvedSampleData = ref(null)

const nodeType = computed(() => {
  return app.$registry.get('node', props.nodeHistory.node_type)
})

const nodeIconClass = computed(() => {
  return nodeType.value.iconClass
})

const nodeTypeLabel = computed(() => {
  return nodeType.value.getHistoryLabel({ nodeHistory: props.nodeHistory })
})

/**
 * When a node runs more than once within a single run (e.g. a "Go to node" jump
 * loops back to it), show which pass this entry corresponds to, e.g. "Run 2".
 */
const passLabel = computed(() => {
  const info = props.passInfoByHistoryId?.[props.nodeHistory.id]
  if (!info || info.total <= 1) return null
  return app.$i18n.t('historySidePanel.runNumber', { n: info.pass })
})

const iterationHasError = (group) => {
  return group.histories.some(
    (h) => h.status === 'error' || props.errorDescendantNodeIds.has(h.node)
  )
}

const hasOwnError = computed(() => props.nodeHistory.status === 'error')

/**
 * An attempt that failed, but whose node's error policy scheduled another one.
 * It doesn't error the run: the outcome of the node is told by its last attempt.
 */
const isRetried = computed(() => props.nodeHistory.status === 'retried')

/**
 * The message is shown for an errored attempt, and for a retried one so that it
 * is clear why the node was retried.
 */
const showMessage = computed(() => hasOwnError.value || isRetried.value)

/**
 * When a node's error policy retried it, every attempt is its own entry. The
 * first attempt is the normal run and carries no label; the later ones are
 * numbered as retries, so with 5 retries the last entry reads "Retry 5".
 */
const retryLabel = computed(() => {
  const attempt = props.nodeHistory.attempt ?? 1
  if (attempt <= 1) return null
  return app.$i18n.t('historySidePanel.retryNumber', { n: attempt - 1 })
})

/**
 * `skipped` is a node that ran without doing anything, e.g. a "Go to node"
 * whose condition resolved to false, so no jump was followed. `waiting` and
 * `started` belong to a run still in progress: the node suspended itself
 * until `resume_at` (e.g. a "Wait" node), or is running right now.
 * `cancelled` is a node the run was stopped at, e.g. a wait that was never
 * resumed because the run was cancelled.
 */
const status = computed(() => {
  const childError = props.errorDescendantNodeIds.has(props.nodeHistory.node)
  if (hasOwnError.value || childError) return 'error'
  if (isRetried.value) return 'retried'
  switch (props.nodeHistory.status) {
    case 'skipped':
    case 'waiting':
    case 'started':
    case 'cancelled':
      return props.nodeHistory.status
    default:
      return 'success'
  }
})

const statusLabel = computed(() => {
  switch (status.value) {
    case 'error':
      return app.$i18n.t('historySidePanel.statusErrorBadge')
    case 'retried':
      return app.$i18n.t('historySidePanel.statusRetriedBadge')
    case 'skipped':
      return app.$i18n.t('historySidePanel.statusSkippedBadge')
    case 'waiting':
      return app.$i18n.t('historySidePanel.statusWaitingBadge')
    case 'started':
      return app.$i18n.t('historySidePanel.statusRunningBadge')
    case 'cancelled':
      return app.$i18n.t('historySidePanel.statusCancelledBadge')
    default:
      return app.$i18n.t('historySidePanel.statusSuccessBadge')
  }
})

const statusBadgeColor = computed(() => {
  switch (status.value) {
    case 'error':
      return 'red'
    case 'retried':
      return 'yellow'
    case 'skipped':
    case 'cancelled':
      return 'neutral'
    case 'waiting':
    case 'started':
      return 'cyan'
    default:
      return 'green'
  }
})

/**
 * When a waiting node is due to resume, in the user's time zone. The label
 * shows only the time of day when the node resumes today, and the date as well
 * when it resumes on another day, since a wait can last for days. The full date
 * is always in the title.
 */
const waitingUntil = computed(() => {
  if (status.value !== 'waiting' || !props.nodeHistory.resume_at) return null
  return moment.utc(props.nodeHistory.resume_at).tz(getUserTimeZone())
})

const waitingUntilLabel = computed(() => {
  if (!waitingUntil.value) return null
  // `isSame` compares the calendar day in the zone of `waitingUntil`, which is
  // the user's.
  const format = waitingUntil.value.isSame(moment(), 'day')
    ? 'HH:mm:ss'
    : 'YYYY-MM-DD HH:mm:ss'
  return app.$i18n.t('historySidePanel.waitingUntil', {
    time: waitingUntil.value.format(format),
  })
})

const waitingUntilTitle = computed(() =>
  waitingUntil.value?.format('YYYY-MM-DD HH:mm:ss')
)

/**
 * A node that is still waiting or running has not produced its result yet, and
 * a waiting one the run was cancelled at never will.
 */
const hasResult = computed(
  () => !['waiting', 'started', 'cancelled'].includes(props.nodeHistory.status)
)

const errorMessage = computed(() => props.nodeHistory.message)

/**
 * Direct children of this node that belong to this node's iteration.
 */
const childNodeHistories = computed(() => {
  const allChildHistories =
    props.childNodeHistoriesByParent[props.nodeHistory.node]
  if (!allChildHistories) return []

  // This node's own iteration_path
  const ownPath = props.nodeHistory.iteration_path

  return allChildHistories.filter((child) => {
    const childPath = child.iteration_path

    const lastDotIndex = childPath.lastIndexOf('.')
    // Strip the child's last segment (its own iteration index) to get the
    // path of the iteration it belongs to. A child at depth 1 has no dot,
    // so its parent's path is "".
    const parentPath = lastDotIndex >= 0 ? childPath.slice(0, lastDotIndex) : ''
    // Keep only the children that belong to this iteration of the parent.
    return parentPath === ownPath
  })
})

const hasChildren = computed(() => childNodeHistories.value.length > 0)

/**
 * Return an array of objects with keys: iteration and histories.
 *
 * iteration: the run number of the current node run.
 * histories: the child node histories for that run.
 *
 * This is used to group child node histories by run, so that we can show
 * Run 1, Run 2, etc and the correct child histories for each run.
 */
const childNodeHistoriesByIteration = computed(() => {
  const iterationsHistories = {}
  for (const childHistory of childNodeHistories.value) {
    const iteration = childHistory.iteration ?? 0
    if (!iterationsHistories[iteration]) iterationsHistories[iteration] = []
    iterationsHistories[iteration].push(childHistory)
  }
  return Object.entries(iterationsHistories)
    .sort((a, b) => Number(a[0]) - Number(b[0]))
    .map(([iteration, histories]) => ({
      iteration: Number(iteration),
      histories,
    }))
})

const openNodeResultButtonContext = () => {
  if (nodeResultButtonContext.value && nodeResultButtonContextToggle.value) {
    nodeResultButtonContext.value.toggle(
      nodeResultButtonContextToggle.value,
      'bottom',
      'left',
      0
    )
  }
}

const showNodeResultModal = async () => {
  fetchingResult.value = true
  try {
    const nodeHistoryId = props.nodeHistory.id
    await store.dispatch('automationHistory/fetchNodeResult', {
      nodeHistoryId,
    })
    let result = store.getters['automationHistory/getNodeResult'](nodeHistoryId)
    // The node itself may be gone: its type decides, as the types of
    // automation nodes return the same for all their services.
    if (result?._error) {
      result = result._error
    } else if (nodeType.value.returnsList() && result?.results) {
      result = result.results
    }
    resolvedSampleData.value = result
    nodeResultModal.value.show()
  } catch (error) {
    notifyIf(error)
  } finally {
    fetchingResult.value = false
  }
}
</script>
