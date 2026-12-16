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
import { useStore } from 'vuex'
import { DEFAULT_SORT_TYPE_KEY } from '@baserow/modules/database/constants'
import EditorPrompt from '@baserow/modules/core/components/EditorPrompt'
import { useEditorPrompt } from '@baserow/modules/core/composables/useEditorPrompt'
import {
  undoableViewSuggestion,
  viewOrderingSuggestions,
} from '@baserow/modules/database/utils/fieldSuggestions'

const props = defineProps({
  workspaceId: { type: Number, default: null },
  view: { type: Object, required: true },
  fields: { type: Array, required: true },
  grouping: Boolean,
  atLimit: Boolean,
  editable: Boolean,
  showControls: Boolean,
})
const emit = defineEmits(['highlight', 'changed'])
const store = useStore()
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
const suggestions = computed(() => {
  const { grouping, view, workspaceId } = props
  const rules = grouping ? view.group_bys : view.sortings
  const operation = grouping ? 'group_by' : 'sort'
  const canCreate = $hasPermission(
    'database.table.view.create_' + operation,
    view,
    workspaceId
  )
  return viewOrderingSuggestions(
    props.fields.filter((field) => {
      const fieldType = $registry.get('field', field.type)
      return grouping
        ? fieldType.getCanGroupByInView(field)
        : fieldType.getCanSortInView(field)
    }),
    rules,
    t,
    {
      grouping,
      atLimit: props.atLimit || !canCreate,
      canUpdate: (rule) =>
        $hasPermission(
          `database.table.view.${operation}.update`,
          rule,
          workspaceId
        ),
      canCreateField: $hasPermission(
        'database.table.create_field',
        view.table,
        workspaceId
      ),
    }
  ).map((example) => {
    if (typeof example === 'string') return example
    const summary = t(
      grouping ? 'viewEditor.groupsUpdated' : 'viewEditor.sortsUpdated',
      { field: example.field.name }
    )
    return undoableViewSuggestion(example.label, summary, (groupId) =>
      applyOrdering(example, groupId)
    )
  })
})

async function applyOrdering({ field, rule, order }, undoRedoActionGroupId) {
  const { grouping, view } = props
  const key = grouping ? 'groupBy' : 'sort'
  if (rule) {
    await store.dispatch(grouping ? 'view/updateGroupBy' : 'view/updateSort', {
      [key]: rule,
      values: { order },
      undoRedoActionGroupId,
    })
  } else {
    const created = await store.dispatch(
      grouping ? 'view/createGroupBy' : 'view/createSort',
      {
        view,
        values: { field: field.id, order, type: DEFAULT_SORT_TYPE_KEY },
        undoRedoActionGroupId,
      }
    )
    rule = created[key]
  }
  emit('changed')
  return { changed_rule_ids: [rule.id] }
}
</script>
