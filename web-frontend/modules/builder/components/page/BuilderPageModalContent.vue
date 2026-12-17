<template>
  <div class="page">
    <component
      :is="section.tag"
      v-for="section in visibleSections"
      :key="section.key"
      :class="section.classNames"
    >
      <PageElement
        v-for="element in section.elements"
        :key="element.id"
        :element="element"
        :mode="mode"
        :application-context-additions="{
          page,
          recordIndexPath: [],
        }"
      />
    </component>
  </div>
</template>

<script setup>
/**
 * Displays the content of a page of the application inside the page modal. The
 * page has its own parameters and data sources, but not the header and footer of
 * the shared page, which the page underneath displays already.
 */
import { computed, inject, provide, unref, watch } from 'vue'
import { useStore } from 'vuex'
import { useNuxtApp } from '#app'
import _ from 'lodash'
import PageElement from '@baserow/modules/builder/components/page/PageElement'
import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'
import { getPageElementSections } from '@baserow/modules/builder/mixins/pageElementSections'

defineOptions({ name: 'BuilderPageModalContent' })

const props = defineProps({
  /**
   * @type {Object} - The page to display.
   */
  page: {
    type: Object,
    required: true,
  },
  /**
   * @type {Object} - The value of each parameter of the page, by name.
   */
  pageParamsValue: {
    type: Object,
    required: true,
  },
  /**
   * @type {Object} - The session of the modal that displayed the page, see
   *  `BuilderPageModalSession` in `useBuilderPageModal`.
   */
  session: {
    type: Object,
    required: true,
  },
})

const store = useStore()
const { $registry } = useNuxtApp()

const mode = inject('mode')
const parentApplicationContext = inject('applicationContext', {})

// What the page starts, like a workflow, may finish after the visitor closed it
// and opened another page: it must not close or replace that one, so it reaches
// the modal through the controller of its session.
const pageModal = props.session.controller

const applicationContext = computed(() => ({
  ...unref(parentApplicationContext),
  pageParamsValue: props.pageParamsValue,
  inPageModal: true,
  pageModal,
}))

provide('builderPageModal', pageModal)
provide('currentPage', props.page)
provide('applicationContext', applicationContext)

const visibleSections = computed(() =>
  getPageElementSections(
    store.getters['element/getRootElements'](props.page),
    $registry
  ).filter((section) => section.elements.length !== 0)
)

const dispatchContext = computed(() =>
  DataProviderType.getAllDataSourceDispatchContext(
    $registry.getAll('builderDataProvider'),
    { ...applicationContext.value, page: props.page }
  )
)

// Refreshes the data sources of the page when what they depend on changes, like
// the main page does.
watch(
  dispatchContext,
  (newDispatchContext, oldDispatchContext) => {
    // Once the session ended, the page opened next may be the same one.
    if (
      props.session.active &&
      !_.isEqual(newDispatchContext, oldDispatchContext)
    ) {
      store.dispatch('dataSourceContent/debouncedFetchPageDataSourceContent', {
        page: props.page,
        data: newDispatchContext,
        mode,
        signal: props.session.signal,
      })
    }
  },
  { deep: true }
)
</script>
