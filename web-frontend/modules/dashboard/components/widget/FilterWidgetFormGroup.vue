<template>
  <FormGroup
    class="dashboard-filter-widget"
    :label="widget.title"
    small-label
    required
    @click="preventLabelActivation"
  >
    <template v-if="isNotApplied || $slots['after-label']" #after-label>
      <slot name="after-label" />
      <Badge
        v-if="isNotApplied"
        v-tooltip="$t('textFilterWidget.notAppliedHelp')"
        color="yellow"
        size="small"
        class="dashboard-filter-widget__not-applied"
        >{{ $t('textFilterWidget.notApplied') }}</Badge
      >
    </template>
    <slot />
  </FormGroup>
</template>

<script setup>
import { useStore } from 'vuex'
import FormGroup from '@baserow/modules/core/components/FormGroup'

const props = defineProps({
  widget: { type: Object, required: true },
  storePrefix: { type: String, default: '' },
})

const store = useStore()
const { $registry } = useNuxtApp()
const isEditMode = computed(
  () => store.getters[`${props.storePrefix}dashboardApplication/isEditMode`]
)

function preventLabelActivation(event) {
  // Let the click bubble for widget selection without forwarding it to the
  // filter control. Releasing the title after a drag also generates a click.
  if (isEditMode.value && event.target.closest('label')) {
    event.preventDefault()
  }
}

const hasConditions = (group) =>
  Boolean(group?.filters?.length || group?.filter_groups?.length)
/**
 * Editors see when the filter changes nothing on the dashboard: it links no
 * widget, or only links without any condition.
 */
const isNotApplied = computed(() => {
  if (!isEditMode.value) return false
  const links = props.widget.target_filters
  if (!links) {
    return !$registry
      .get('dashboardWidget', props.widget.type)
      .getTargetWidgetIds(props.widget).length
  }
  return !links.some(
    (link) =>
      link.enabled !== false &&
      (hasConditions(link.group) ||
        (link.empty_behavior === 'apply_alternative' &&
          hasConditions(link.alternative_group)))
  )
})
</script>
