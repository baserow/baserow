<template>
  <ABFormGroup
    :label="resolvedLabel"
    :label-format="element.label?.format"
    :required="element.required"
    :error-message="displayFormDataError ? $t('error.requiredField') : ''"
    :style="getStyleOverride('input')"
  >
    <ABDropdown
      ref="recordSelectorDropdown"
      :model-value="inputValue"
      :show-search="adhocSearchEnabled"
      :emit-search="adhocSearchEnabled"
      class="choice-element"
      :placeholder="resolvedPlaceholder"
      :multiple="element.multiple"
      :clearable="!element.multiple && !element.required"
      :before-show="beforeShow"
      @hide="onFormElementTouch"
      @update:model-value="onSelectionChange"
      @query-change="adhocSearch = $event"
      @scroll="infiniteScroll?.handleScroll($event)"
    >
      <template #value>
        <template v-if="loading">
          <div class="loading" />
        </template>
        <span class="ab-dropdown__selected-text">
          {{ selectedValueDisplay }}
        </span>
      </template>
      <template #emptyState>
        {{
          adhocSearchEnabled
            ? $t('recordSelectorElement.emptyAdhocState', {
                query: adhocSearch,
              })
            : $t('recordSelectorElement.emptyState')
        }}
      </template>
      <template #defaultValue>
        <template v-if="loading">
          <div class="loading" />
        </template>
        <span class="ab-dropdown__selected-placeholder">{{
          resolvedPlaceholder ? resolvedPlaceholder : $t('action.makeChoice')
        }}</span>
      </template>
      <InfiniteScroll
        ref="infiniteScroll"
        :current-count="currentOffset"
        :has-more-page="hasMorePage"
        :loading="loading"
        :reverse="false"
        :render-end="false"
        @load-next-page="nextPage"
      >
        <template #default>
          <ABDropdownItem
            v-for="{ value, name, nameSuffix } in resolvedOptions"
            :key="value"
            :name="`${name}${nameSuffix ? ` - ${nameSuffix}` : ''}`"
            :value="value"
            :disabled="workflowActionsInProgress"
          />
        </template>
      </InfiniteScroll>
    </ABDropdown>
  </ABFormGroup>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  toRef,
  unref,
  watch,
} from 'vue'
import { useNuxtApp } from '#app'
import _ from 'lodash'
import { ensureString } from '@baserow/modules/core/utils/validator'
import InfiniteScroll from '@baserow/modules/core/components/helpers/InfiniteScroll.vue'
import { useCollectionElement } from '@baserow/modules/builder/composables/useCollectionElement'
import { useFormElement } from '@baserow/modules/builder/composables/useFormElement'
import DataSourceService from '@baserow/modules/builder/services/dataSource'
import { handleDispatchError } from '@baserow/modules/builder/utils/error'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

const props = defineProps({
  element: {
    type: Object,
    required: true,
  },
  applicationContextAdditions: {
    type: Object,
    default: undefined,
  },
})

const nuxtApp = useNuxtApp()
const { $client, $store, $i18n } = nuxtApp
const { t } = $i18n

const recordSelectorDropdown = ref(null)
const infiniteScroll = ref(null)
const loading = ref(false)
const openedOnce = ref(false)
const defaultValueOptions = ref([])
let shouldDebounceDefaultValue = false
let defaultValueTimeout

const collection = useCollectionElement(
  {
    element: toRef(props, 'element'),
    applicationContextAdditions: computed(() => ({
      ...props.applicationContextAdditions,
      dataScope: DATA_SCOPES.PRECEDING_FORM_DATA,
    })),
  },
  { shouldFetch: () => openedOnce.value }
)
const {
  elementType,
  builder,
  applicationContext,
  resolveFormula,
  isEditMode,
  getStyleOverride,
  workflowActionsInProgress,
  fireEvent,
  dataSource,
  dataSourceType,
  adhocSearch,
  currentOffset,
  hasMorePage,
  fetchContent,
  loadMore,
} = collection
const {
  inputValue,
  resolvedDefaultValue,
  displayFormDataError,
  handleFormElementChange,
  onFormElementEdit,
  onFormElementTouch,
  setFormData,
} = useFormElement(collection)

const adhocSearchEnabled = computed(
  () =>
    elementType.value.adhocSearchableProperties(props.element, dataSource.value)
      .length > 0
)
const resolvedLabel = computed(() =>
  ensureString(resolveFormula(props.element.label))
)
const resolvedPlaceholder = computed(() =>
  ensureString(resolveFormula(props.element.placeholder))
)

// All repetitions use the selector's own options stored on the element.
const elementContent = computed(() =>
  $store.getters['elementContent/getElementContent'](props.element)
)
const fallbackOptions = computed(() =>
  asRecordIds(resolvedDefaultValue.value).map((id) => ({
    value: id,
    name: t('recordSelectorElementForm.record', { id }),
    nameSuffix: '',
  }))
)
const resolvedOptions = computed(() => {
  const serviceType = dataSourceType.value
  const source = dataSource.value
  const options = serviceType
    ? elementContent.value.map((record, recordIndex) => ({
        value: record
          ? record[serviceType.getIdProperty(source, record)]
          : null,
        nameSuffix: ensureString(
          resolveFormula(props.element.option_name_suffix, (context) => ({
            ...context,
            dataScope: DATA_SCOPES.INCLUDE_TARGET_ELEMENT,
            // Suffixes use the option row rather than the enclosing Repeat row.
            recordIndexPath: [recordIndex],
          }))
        ),
        name:
          serviceType.getRecordName(source, record || {}) ||
          t('recordSelectorElementForm.record', { id: recordIndex }),
      }))
    : []

  // Include default records even when their page has not been loaded yet.
  return _.uniqBy(
    [...options, ...defaultValueOptions.value, ...fallbackOptions.value],
    'value'
  )
})
const selectedValueDisplay = computed(() => {
  if (props.element.multiple) {
    return resolvedOptions.value
      .filter(({ value }) => inputValue.value?.includes(value))
      .map(({ name }) => name)
      .join(', ')
  }
  return resolvedOptions.value.find(({ value }) => value === inputValue.value)
    ?.name
})

function asRecordIds(value) {
  if (props.element.multiple) {
    return value
  }
  return value === null ? [] : [value]
}

async function refreshSelectedValue() {
  await nextTick()
  recordSelectorDropdown.value?.forceRefreshSelectedValue()
}

async function beforeShow() {
  if (!openedOnce.value) {
    openedOnce.value = true
    loading.value = true
    try {
      await fetchContent([0, props.element.items_per_page])
    } finally {
      loading.value = false
    }
  }
}

async function nextPage() {
  loading.value = true
  try {
    await loadMore()
  } finally {
    loading.value = false
  }
}

async function onSelectionChange(value) {
  if (workflowActionsInProgress.value) {
    return
  }

  const changed = !_.isEqual(inputValue.value, value)
  inputValue.value = value
  handleFormElementChange()

  if (
    !changed ||
    isEditMode.value ||
    applicationContext.value.mode === 'editing'
  ) {
    return
  }

  onFormElementEdit()
  // Let the form data watcher store the selection before the workflow reads it.
  await nextTick()
  return fireEvent(elementType.value.getEventByName(props.element, 'change'))
}

async function updateDefaultRecordNames(value) {
  const source = dataSource.value
  const serviceType = dataSourceType.value
  if (!source || applicationContext.value.withoutLiveData) {
    defaultValueOptions.value = []
    return
  }

  const recordIds = asRecordIds(value)
  if (recordIds.length === 0) {
    return
  }

  const locallyResolvedOptions = []
  const unresolvedRecordIds = []
  for (const recordId of recordIds) {
    const name = serviceType.getRecordNameFromId(source, recordId)
    if (name === null || name === undefined) {
      unresolvedRecordIds.push(recordId)
    } else {
      locallyResolvedOptions.push({ value: recordId, name })
    }
  }

  if (unresolvedRecordIds.length === 0) {
    defaultValueOptions.value = locallyResolvedOptions
    await refreshSelectedValue()
    return
  }

  loading.value = true
  try {
    // The editor renders some Repeat instances in public display mode while
    // the page still uses editor credentials.
    const data = await DataSourceService($client).getRecordNames(
      props.element.data_source_id,
      unresolvedRecordIds,
      applicationContext.value.mode,
      unref(builder).id
    )
    defaultValueOptions.value = [
      ...locallyResolvedOptions,
      ...Object.entries(data).map(([value, name]) => ({
        value: serviceType.parseRecordId(value),
        name,
      })),
    ]
    await refreshSelectedValue()
  } catch (error) {
    handleDispatchError(
      error,
      nuxtApp,
      t('builderToast.errorDataSourceDispatch', { name: source.name })
    )
  } finally {
    loading.value = false
  }
}

watch(
  resolvedDefaultValue,
  async (value, previousValue) => {
    if (_.isEqual(value, previousValue)) {
      return
    }
    await refreshSelectedValue()
    if (!shouldDebounceDefaultValue) {
      await updateDefaultRecordNames(value)
      shouldDebounceDefaultValue = true
    } else {
      clearTimeout(defaultValueTimeout)
      defaultValueTimeout = setTimeout(
        () => updateDefaultRecordNames(value),
        500
      )
    }
  },
  { immediate: true }
)
watch(
  () => props.element.data_source_id,
  () => updateDefaultRecordNames(resolvedDefaultValue.value)
)
watch(
  () => props.element.multiple,
  () => setFormData(resolvedDefaultValue.value)
)
onBeforeUnmount(() => clearTimeout(defaultValueTimeout))
</script>
