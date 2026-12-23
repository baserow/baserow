<template>
  <!-- The frame is shared with the list of the official templates. -->
  <div class="template-list user-template-list">
    <div
      class="template-list__head"
      :class="{ 'template-list__head--centered': $slots.head }"
    >
      <slot name="head">
        <div class="template-list__title">
          {{ $t('userTemplateList.title') }}
        </div>
      </slot>
    </div>
    <div class="user-template-list__body">
      <Alert v-if="deleteOnly" type="info-neutral" class="margin-bottom-0">
        <p>{{ $t('userTemplateList.turnedOff') }}</p>
      </Alert>
      <div v-if="!loaded" class="user-template-list__loading">
        <div class="loading"></div>
      </div>
      <TemplateEmptyState
        v-else-if="failed"
        icon="iconoir-warning-triangle"
        :title="$t('userTemplateList.errorTitle')"
        :description="$t('userTemplateList.errorDescription')"
      >
        <Button type="secondary" :loading="loading" @click="refresh()">
          {{ $t('userTemplateList.retry') }}
        </Button>
      </TemplateEmptyState>
      <template v-else-if="isEmpty">
        <div class="user-template-list__title">
          {{ $t('userTemplateList.title') }}
        </div>
        <TemplateEmptyState
          icon="iconoir-box"
          :title="$t('userTemplateList.emptyTitle')"
          :description="
            deleteOnly
              ? ''
              : createDisabledReason || $t('userTemplateList.emptyDescription')
          "
        >
          <Button
            v-if="!deleteOnly && !createDisabledReason"
            icon="iconoir-plus"
            @click="emit('create')"
          >
            {{ $t('userTemplateList.newTemplate') }}
          </Button>
        </TemplateEmptyState>
      </template>
      <template v-else>
        <div class="user-template-list__toolbar">
          <div class="user-template-list__title">
            {{ $t('userTemplateList.count', { count }) }}
          </div>
          <FormInput
            ref="searchInput"
            v-model="search"
            class="user-template-list__search"
            icon-left="iconoir-search"
            :placeholder="$t('userTemplateList.search')"
          ></FormInput>
          <span
            v-if="!deleteOnly"
            v-tooltip:[TOOLTIP_OPTIONS]="createDisabledReason || null"
          >
            <Button
              icon="iconoir-plus"
              :disabled="!!createDisabledReason"
              @click="emit('create')"
            >
              {{ $t('userTemplateList.newTemplate') }}
            </Button>
          </span>
        </div>
        <TemplateEmptyState
          v-if="templates.length === 0"
          :query="loadedSearch"
        ></TemplateEmptyState>
        <div v-else class="user-template-list__table">
          <div class="user-template-list__row user-template-list__row--head">
            <div class="user-template-list__cell">
              {{ $t('userTemplateList.name') }}
            </div>
            <div class="user-template-list__cell">
              {{ $t('userTemplateList.visibility') }}
            </div>
            <div class="user-template-list__cell">
              {{ $t('userTemplateList.lastUpdated') }}
            </div>
            <div class="user-template-list__cell">
              {{ $t('userTemplateList.used') }}
            </div>
            <div class="user-template-list__cell"></div>
          </div>
          <InfiniteScroll
            class="user-template-list__scroll"
            :current-count="templates.length"
            :max-count="count"
            :page-size="PAGE_SIZE"
            :loading="loading"
            :render-end="false"
            fill
            @load-next-page="fetchNextPage"
          >
            <div
              v-for="template in templates"
              :key="template.id"
              class="user-template-list__row"
              :class="{ 'user-template-list__row--static': deleteOnly }"
              @click="select(template)"
            >
              <!-- The name takes the keyboard, so that the actions button isn't
              nested in another interactive element. -->
              <div
                class="user-template-list__cell user-template-list__name"
                :role="deleteOnly ? null : 'button'"
                :tabindex="deleteOnly ? null : 0"
                @keydown.enter.prevent="select(template)"
                @keydown.space.prevent="select(template)"
              >
                <div class="user-template-list__icon">
                  <i :class="getTemplateIconClass(template.icon)"></i>
                </div>
                <div class="user-template-list__name-text">
                  <div class="user-template-list__name-title">
                    {{ template.name }}
                  </div>
                  <div
                    v-if="template.description"
                    class="user-template-list__description"
                  >
                    {{ template.description }}
                  </div>
                </div>
              </div>
              <div class="user-template-list__cell user-template-list__state">
                <Badge
                  v-tooltip:[REASON_TOOLTIP_OPTIONS]="template.reason || null"
                  :color="getState(template.state, $i18n.t).color"
                  rounded
                  ><i
                    v-if="getState(template.state, $i18n.t).icon"
                    class="user-template-list__state-icon"
                    :class="getState(template.state, $i18n.t).icon"
                  ></i
                  >{{ getState(template.state, $i18n.t).label }}</Badge
                >
                <Badge v-if="showsListed(template)" color="neutral" rounded>{{
                  $t('userTemplateList.stateListed')
                }}</Badge>
              </div>
              <div class="user-template-list__cell user-template-list__updated">
                {{ getHumanAgoLabel($i18n.t, template.updated_on) }}
              </div>
              <div class="user-template-list__cell user-template-list__used">
                <i18n-t
                  keypath="userTemplateList.usedTimes"
                  :plural="template.install_count"
                  scope="global"
                  tag="span"
                >
                  <template #count>
                    <span class="user-template-list__used-count">{{
                      template.install_count
                    }}</span>
                  </template>
                </i18n-t>
              </div>
              <div class="user-template-list__cell user-template-list__actions">
                <ButtonIcon
                  v-if="!deleteOnly && template.state !== 'blocked'"
                  :aria-label="$t('userTemplateList.privateLink')"
                  type="secondary"
                  size="small"
                  icon="iconoir-link"
                  class="user-template-list__link"
                  :class="{
                    'user-template-list__link--shared':
                      template.private_link_token,
                  }"
                  :active="privateLinkOpenId === template.id"
                  :title="$t('userTemplateList.privateLink')"
                  @click.stop="togglePrivateLink($event, template)"
                ></ButtonIcon>
                <ButtonIcon
                  :aria-label="$t('userTemplateList.actions')"
                  type="secondary"
                  size="small"
                  icon="iconoir-more-vert"
                  class="user-template-list__more"
                  :active="focusedTemplate?.id === template.id"
                  :title="$t('userTemplateList.actions')"
                  @click.stop="toggleActions($event, template)"
                ></ButtonIcon>
              </div>
            </div>
          </InfiniteScroll>
          <Context ref="actionsContext" @hidden="focusedTemplate = null">
            <ul class="context__menu">
              <li v-if="!deleteOnly" class="context__menu-item">
                <a
                  class="context__menu-item-link"
                  @click.prevent="edit('details')"
                >
                  <i class="context__menu-item-icon iconoir-edit-pencil"></i>
                  {{ $t('userTemplateList.editDetails') }}
                </a>
              </li>
              <li v-if="!deleteOnly" class="context__menu-item">
                <a
                  class="context__menu-item-link"
                  @click.prevent="edit('content')"
                >
                  <i class="context__menu-item-icon iconoir-refresh-double"></i>
                  {{ $t('userTemplateList.updateContent') }}
                </a>
              </li>
              <li
                v-if="!deleteOnly && canMakePublic(focusedTemplate)"
                class="context__menu-item"
              >
                <a
                  class="context__menu-item-link"
                  @click.prevent="changeVisibility('make-public')"
                >
                  <i class="context__menu-item-icon baserow-icon-eye"></i>
                  {{
                    makePublicResubmits(focusedTemplate)
                      ? $t('userTemplateList.submitForReviewAgain')
                      : $t('userTemplateList.makePublic')
                  }}
                </a>
              </li>
              <li
                v-if="!deleteOnly && canMakePrivate(focusedTemplate)"
                class="context__menu-item"
              >
                <a
                  class="context__menu-item-link"
                  @click.prevent="changeVisibility('make-private')"
                >
                  <i class="context__menu-item-icon baserow-icon-eye-off"></i>
                  {{ $t('userTemplateList.makePrivate') }}
                </a>
              </li>
              <li
                v-if="!deleteOnly && focusedCopyLinkItem"
                class="context__menu-item context__menu-item--with-separator"
              >
                <a
                  class="context__menu-item-link"
                  @click.prevent="
                    copyLink(focusedCopyLinkItem.url, copied, focusedTemplate, {
                      source: 'browser',
                    })
                  "
                >
                  <i class="context__menu-item-icon iconoir-link"></i>
                  {{ $t(focusedCopyLinkItem.label) }}
                  <Copied ref="copied"></Copied>
                </a>
              </li>
              <li
                v-if="canInstall(focusedTemplate, isStaff)"
                class="context__menu-item"
                :class="{
                  'context__menu-item--with-separator':
                    !deleteOnly && !focusedCopyLinkItem,
                }"
              >
                <a
                  class="context__menu-item-link"
                  :class="{
                    'context__menu-item-link--loading':
                      focusedTemplate && isDownloading(focusedTemplate),
                  }"
                  @click.prevent="downloadTemplate()"
                >
                  <i class="context__menu-item-icon iconoir-download"></i>
                  {{ $t('userTemplateList.download') }}
                </a>
              </li>
              <li
                class="context__menu-item"
                :class="{
                  'context__menu-item--with-separator':
                    !deleteOnly || canInstall(focusedTemplate, isStaff),
                }"
              >
                <a
                  class="context__menu-item-link context__menu-item-link--delete"
                  @click.prevent="askToDelete()"
                >
                  <i class="context__menu-item-icon iconoir-bin"></i>
                  {{ $t('userTemplateList.delete') }}
                </a>
              </li>
            </ul>
          </Context>
          <UserTemplatePrivateLinkContext
            ref="privateLinkContext"
            :template="privateLinkTemplate"
            @changed="replace"
            @shown="privateLinkOpenId = privateLinkTemplate?.id"
            @hidden="privateLinkOpenId = null"
          ></UserTemplatePrivateLinkContext>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useNuxtApp, useRuntimeConfig } from '#app'
import debounce from 'lodash/debounce'

import TemplateService from '@baserow/modules/core/services/template'
import { getHumanAgoLabel } from '@baserow/modules/core/utils/date'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { getTemplateIconClass } from '@baserow/modules/core/utils/templateIcons'
import {
  canInstall,
  canMakePrivate,
  canMakePublic,
  makePublicResubmits,
  getCopyLinkItem,
  getCopyLinkKind,
} from '@baserow/modules/core/utils/userTemplate'
import { useCopyLink } from '@baserow/modules/core/composables/useCopyLink'
import { useUserTemplateDownload } from '@baserow/modules/core/composables/useUserTemplateDownload'
import InfiniteScroll from '@baserow/modules/core/components/helpers/InfiniteScroll'
import TemplateEmptyState from '@baserow/modules/core/components/template/TemplateEmptyState'
import {
  getState,
  showsListed,
} from '@baserow/modules/core/components/template/userTemplateStates'
import UserTemplatePrivateLinkContext from '@baserow/modules/core/components/template/UserTemplatePrivateLinkContext'

const PAGE_SIZE = 20

// The tooltips hold sentences, which don't fit in one line.
const TOOLTIP_OPTIONS = { contentClasses: 'tooltip__content--expandable' }
const REASON_TOOLTIP_OPTIONS = {
  contentClasses: [
    'tooltip__content--expandable',
    'user-template-list__reason',
  ],
}

const props = defineProps({
  // Whether the list is shown. A hidden list must not claim the search shortcut,
  // because only the listener with the highest priority receives it.
  active: {
    type: Boolean,
    required: false,
    default: true,
  },
  deleteOnly: {
    type: Boolean,
    required: false,
    default: false,
  },
})

// `delete` asks to delete a template, which `remove` then drops from the list.
// `make-public` and `make-private` ask to change whether a template is listed,
// which `replace` then shows.
const emit = defineEmits([
  'selected',
  'create',
  'edit',
  'delete',
  'make-public',
  'make-private',
])

const { $client, $i18n, $priorityBus, $registry, $router, $store } =
  useNuxtApp()
const { copyLink } = useCopyLink()
const config = useRuntimeConfig()
const isStaff = computed(() => $store.getters['auth/isStaff'])

const searchInput = ref(null)
const actionsContext = ref(null)
// The template whose actions are shown.
const focusedTemplate = ref(null)
const focusedCopyLinkItem = computed(() =>
  focusedTemplate.value
    ? getCopyLinkItem(
        getCopyLinkKind(focusedTemplate.value),
        focusedTemplate.value,
        $router,
        config.public.publicWebFrontendUrl
      )
    : null
)
const copied = ref(null)
const privateLinkContext = ref(null)
const privateLinkTemplate = ref(null)
const privateLinkOpenId = ref(null)
const { isDownloading, download } = useUserTemplateDownload()
const search = ref('')
const templates = ref([])
const count = ref(0)
const loading = ref(false)
const loaded = ref(false)
// Whether the templates couldn't be loaded, while none are shown yet, or a
// refresh failed, see `refresh`.
const failed = ref(false)
// The search the shown templates were loaded with.
const loadedSearch = ref('')

// Only the response of the latest request is used, so that a slow response of an
// older search can't replace the results of the current one.
let lastRequest = 0
// When the shown templates were last loaded, see `remove`.
let loadedAt = 0

// Nothing found without a search: the user hasn't created any template yet.
const isEmpty = computed(() => count.value === 0 && loadedSearch.value === '')

const workspaces = computed(() => $store.getters['workspace/getAll'])

// A template is created from a workspace with content. Explains why the user
// can't create one, or is null when they can. The permissions are only checked
// by the wizard, which fetches them.
const createDisabledReason = computed(() => {
  if (workspaces.value.length === 0) {
    return $i18n.t('userTemplateList.noWorkspace')
  }
  // Not counting types the user can't use, like Agents without their flag.
  const hasContent = workspaces.value.some((workspace) =>
    $store.getters['application/getAllOfWorkspace'](workspace).some(
      (application) =>
        $registry.get('application', application.type).canBeCreated()
    )
  )
  return hasContent ? null : $i18n.t('userTemplateList.noContent')
})

/**
 * @param {boolean} required Whether the shown templates can't be kept when the
 *   page can't be loaded, see `refresh`.
 */
async function fetchPage(
  offset,
  requestSearch = search.value,
  required = false
) {
  const request = ++lastRequest
  loading.value = true
  try {
    const { data } = await TemplateService($client).fetchOwn({
      offset,
      limit: PAGE_SIZE,
      search: requestSearch,
    })
    if (request !== lastRequest) {
      return
    }
    templates.value =
      offset === 0 ? data.results : [...templates.value, ...data.results]
    count.value = data.count
    loadedSearch.value = requestSearch
    loadedAt = performance.now()
    failed.value = false
  } catch (error) {
    if (request === lastRequest) {
      notifyIf(error, 'templates')
      failed.value = failed.value || !loaded.value || required
    }
  } finally {
    if (request === lastRequest) {
      loaded.value = true
      loading.value = false
    }
  }
}

function fetchNextPage() {
  return fetchPage(templates.value.length, loadedSearch.value)
}

/**
 * Loads the first page again, for example after a template was created. When it
 * fails, the shown templates might be out of sync with the server, for example
 * missing one after a deletion, so the error is shown and the user can retry.
 */
function refresh() {
  return fetchPage(0, search.value, true)
}

function select(template) {
  if (!props.deleteOnly) {
    emit('selected', template)
  }
}

/**
 * Opens the actions of a template next to the clicked button, or closes them when
 * they're already open for it.
 */
function toggleActions(event, template) {
  const open =
    actionsContext.value.isOpen() && focusedTemplate.value?.id === template.id
  focusedTemplate.value = template
  actionsContext.value.toggle(
    event.currentTarget,
    'bottom',
    'right',
    4,
    0,
    !open
  )
}

/**
 * Opens the private link of a template next to the clicked button, or closes it
 * when it's already open for it.
 */
function togglePrivateLink(event, template) {
  const open =
    privateLinkContext.value.isOpen() &&
    privateLinkTemplate.value?.id === template.id
  privateLinkTemplate.value = template
  privateLinkContext.value.toggle(
    event.currentTarget,
    'bottom',
    'right',
    4,
    0,
    !open
  )
}

function edit(mode) {
  const template = focusedTemplate.value
  actionsContext.value.hide()
  emit('edit', template, mode)
}

/**
 * The menu stays open, showing the loading state, until the download started.
 * Hiding it clears the focused template, so it's read first. When the menu of
 * another row was opened in the meantime, that one stays open.
 */
async function downloadTemplate() {
  // The user's own templates, so their latest revision is shown.
  const template = focusedTemplate.value
  const downloaded = await download(template, { source: 'browser' })
  if (downloaded && focusedTemplate.value?.id === template.id) {
    actionsContext.value?.hide()
  }
}

function askToDelete() {
  const template = focusedTemplate.value
  actionsContext.value.hide()
  emit('delete', template)
}

function changeVisibility(event) {
  const template = focusedTemplate.value
  actionsContext.value.hide()
  emit(event, template)
}

/**
 * Shows the changed state of a loaded template in its row and its private link.
 * It keeps its row, the order is refreshed when the list is loaded again.
 *
 * @param {object} template The template as listed in the user's templates.
 */
function replace(template) {
  const index = templates.value.findIndex(({ id }) => id === template.id)
  if (index !== -1) {
    templates.value.splice(index, 1, template)
  }
  if (privateLinkTemplate.value?.id === template.id) {
    privateLinkTemplate.value = template
  }
}

/**
 * Drops a deleted template from the loaded ones without loading them again. When
 * it isn't loaded, for example because a refresh dropped the later pages, the first
 * page is loaded again so that the count is right. It's loaded again too while a
 * page loads, or when one was loaded after the deletion was requested, because that
 * page's offset and count might already account for the deleted template.
 *
 * @param {number} templateId The id of the deleted template.
 * @param {number} requestedAt The `performance.now()` at which the deletion was
 *   requested.
 */
function remove(templateId, requestedAt = performance.now()) {
  const index = templates.value.findIndex(({ id }) => id === templateId)
  const reload = index === -1 || loading.value || loadedAt >= requestedAt
  if (index !== -1) {
    templates.value.splice(index, 1)
    count.value = Math.max(count.value - 1, 0)
  }
  if (reload) {
    refresh()
  }
}

const searchChanged = debounce(() => fetchPage(0), 300)

watch(search, searchChanged)

function searchStarted({ event }) {
  event.preventDefault()
  searchInput.value?.focus()
}

function listenToSearch(active) {
  $priorityBus.$off('start-search', searchStarted)
  if (active) {
    $priorityBus.$on('start-search', $priorityBus.level.HIGH, searchStarted)
  }
}

onMounted(() => {
  fetchPage(0)
  listenToSearch(props.active)
})
watch(() => props.active, listenToSearch)

onBeforeUnmount(() => {
  searchChanged.cancel()
  $priorityBus.$off('start-search', searchStarted)
})

defineExpose({ refresh, remove, replace })
</script>
