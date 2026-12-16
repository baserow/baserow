<template>
  <div v-if="showControls || showPrompt" class="context__footer">
    <slot />
    <div class="context__footer-end">
      <slot name="end" />
      <EditorPrompt
        v-if="showPrompt"
        :key="view.id"
        :workspace-id="workspaceId"
        :label="view.name"
        :title="t(grouping ? 'viewEditor.groups' : 'viewEditor.sorts')"
        :link-label="
          t(grouping ? 'viewEditor.groupsTooltip' : 'viewEditor.sortsTooltip')
        "
        :placeholder="
          t(
            grouping
              ? 'viewEditor.groupsPlaceholder'
              : 'viewEditor.sortsPlaceholder'
          )
        "
        :action="grouping ? 'edit_view_group_bys' : 'edit_view_sorts'"
        :parameters="{ view_id: view.id }"
        :suggestions="suggestions"
        @active="$event && $emit('highlight', [])"
        @completed="$emit('highlight', $event.changed_rule_ids || [])"
      />
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import EditorPrompt from '@baserow/modules/core/components/EditorPrompt'
import { useEditorPrompt } from '@baserow/modules/core/composables/useEditorPrompt'
import { viewOrderingSuggestions } from '@baserow/modules/database/utils/fieldSuggestions'

const props = defineProps({
  workspaceId: { type: Number, default: null },
  view: { type: Object, required: true },
  fields: { type: Array, required: true },
  grouping: Boolean,
  atLimit: Boolean,
  editable: Boolean,
  showControls: Boolean,
})
defineEmits(['highlight'])
const { t } = useI18n()
const { $registry, $hasPermission } = useNuxtApp()
const { component } = useEditorPrompt(() => props.workspaceId)
const showPrompt = computed(
  () =>
    props.editable &&
    !!component.value &&
    $hasPermission(
      'database.table.list_fields',
      props.view.table,
      props.workspaceId
    )
)
const suggestions = computed(() =>
  viewOrderingSuggestions(
    props.fields.filter((field) => {
      const fieldType = $registry.get('field', field.type)
      return props.grouping
        ? fieldType.getCanGroupByInView(field)
        : fieldType.getCanSortInView(field)
    }),
    props.grouping ? props.view.group_bys : props.view.sortings,
    t,
    {
      grouping: props.grouping,
      atLimit: props.atLimit,
      canCreateField: $hasPermission(
        'database.table.create_field',
        props.view.table,
        props.workspaceId
      ),
    }
  )
)
</script>
