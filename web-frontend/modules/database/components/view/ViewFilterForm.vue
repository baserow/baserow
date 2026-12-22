<template>
  <div data-editor-prompt-host class="filters__content">
    <div
      v-if="view.filters.length === 0"
      v-auto-overflow-scroll
      class="filters__none filters__none--scrollable"
    >
      <div class="filters__none-title">
        {{ $t('viewFilterContext.noFilterTitle') }}
      </div>
      <div class="filters__none-description">
        {{ $t('viewFilterContext.noFilterText') }}
      </div>
    </div>

    <ViewFieldConditionsForm
      v-if="view.filters.length > 0"
      :filters="view.filters"
      :filter-groups="view.filter_groups"
      :disable-filter="disableFilter"
      :filter-type="view.filter_type"
      :fields="fields"
      :view="view"
      :is-public-view="isPublicView"
      :read-only="readOnly"
      :add-condition-string="$t('viewFilterContext.addFilter')"
      :add-condition-group-string="$t('viewFilterContext.addFilterGroup')"
      scrollable
      class="filters__items--with-padding"
      @add-filter="addFilter($event)"
      @add-filter-group="addFilter($event)"
      @delete-filter="deleteFilter($event)"
      @delete-filter-group="deleteFilterGroup($event)"
      @update-filter="updateFilter($event)"
      @update-filter-type="updateFilterType(view, $event)"
    >
      <component
        :is="filterContextComponent"
        v-if="filterContextComponent"
        :view="view"
        :fields="fields"
        :database="database"
        :read-only="readOnly"
      />
    </ViewFieldConditionsForm>
    <div v-if="!disableFilter" class="context__footer filters__footer">
      <ButtonText icon="iconoir-plus" @click.prevent="addFilter()">
        {{ $t('viewFilterContext.addFilter') }}</ButtonText
      >

      <ButtonText
        icon="iconoir-plus"
        @click.prevent="addFilter({ filterGroupId: sortableUid() })"
      >
        {{ $t('viewFilterContext.addFilterGroup') }}</ButtonText
      >

      <ButtonText
        v-if="canCopyConfiguration"
        icon="iconoir-copy"
        @click.prevent="$refs.copyViewConfigurationModal.show(['filters'])"
      >
        {{ $t('viewFilterContext.copyFromView') }}</ButtonText
      >

      <div class="filters__footer-end">
        <SwitchInput
          v-if="view.filters.length > 0"
          small
          :value="view.filters_disabled"
          @input="updateView(view, { filters_disabled: $event })"
          >{{ $t('viewFilterContext.disableAllFilters') }}</SwitchInput
        >
        <EditorPrompt
          v-if="
            !readOnly &&
            !isPublicView &&
            $hasPermission(
              'database.table.view.create_filter',
              view,
              database.workspace.id
            )
          "
          :key="view.id"
          :label="view.name"
          action="edit_view_filters"
          :link-label="$t('viewEditor.filtersTooltip')"
          :title="$t('viewEditor.filters')"
          :placeholder="$t('viewEditor.filtersPlaceholder')"
          :suggestions="suggestions"
          :workspace-id="database.workspace.id"
          :parameters="{ view_id: view.id }"
          :describe-result="describeChanges"
          @active="$event && (highlightedFilterIds = [])"
          @completed="filtersApplied"
        />
      </div>
    </div>
    <CopyViewConfigurationModal
      ref="copyViewConfigurationModal"
      :view="view"
      :database="database"
    ></CopyViewConfigurationModal>
  </div>
</template>

<script>
import { computed } from 'vue'
import {
  canSwitchFilterOperator,
  createSampler,
  viewConditionSuggestions,
  undoableViewSuggestion,
} from '@baserow/modules/database/utils/fieldSuggestions'
import EditorPrompt from '@baserow/modules/core/components/EditorPrompt'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { ulid } from 'ulid'
import ViewFieldConditionsForm from '@baserow/modules/database/components/view/ViewFieldConditionsForm'
import CopyViewConfigurationModal from '@baserow/modules/database/components/view/CopyViewConfigurationModal'
import { getCompatibleSourceViews } from '@baserow/modules/database/utils/copyViewConfiguration'
import { hasCompatibleFilterTypes } from '@baserow/modules/database/utils/field'
import viewFilterTypes from '@baserow/modules/database/mixins/viewFilterTypes'

export default {
  name: 'ViewFilterForm',
  components: {
    EditorPrompt,
    ViewFieldConditionsForm,
    CopyViewConfigurationModal,
  },
  mixins: [viewFilterTypes],
  provide() {
    return {
      highlightedViewFilters: computed(
        () => new Set(this.highlightedFilterIds)
      ),
    }
  },
  props: {
    fields: {
      type: Array,
      required: true,
    },
    view: {
      type: Object,
      required: true,
    },
    database: {
      type: Object,
      required: true,
    },
    isPublicView: {
      type: Boolean,
      required: false,
      default: false,
    },
    readOnly: {
      type: Boolean,
      required: true,
    },
    disableFilter: {
      type: Boolean,
      required: true,
    },
  },
  emits: ['changed'],
  data() {
    return { highlightedFilterIds: [] }
  },
  computed: {
    suggestions() {
      const { view, fields, filterTypes, $t, $store } = this
      const examples = viewConditionSuggestions(
        fields,
        view.filters,
        filterTypes,
        $t,
        this.pickSuggestion
      ).map(({ label, field, values }) =>
        undoableViewSuggestion(
          label,
          $t('viewEditor.filterAdded', { field: field.name }),
          async (undoRedoActionGroupId) => {
            const { filter } = await $store.dispatch('view/createFilter', {
              view,
              field,
              values: { ...values },
              emitEvent: false,
              focus: false,
              undoRedoActionGroupId,
            })
            return { changed_filter_ids: [filter.id] }
          }
        )
      )
      const workspaceId = this.database.workspace.id
      if (
        canSwitchFilterOperator(view) &&
        this.$hasPermission('database.table.view.update', view, workspaceId)
      ) {
        const operator = view.filter_type === 'OR' ? 'AND' : 'OR'
        examples.unshift(
          undoableViewSuggestion(
            $t(
              operator === 'AND'
                ? 'fieldSuggestions.matchAll'
                : 'fieldSuggestions.matchAny'
            ),
            $t('viewEditor.operatorChanged', { operator }),
            (undoRedoActionGroupId) =>
              $store.dispatch('view/update', {
                view,
                values: { filter_type: operator },
                undoRedoActionGroupId,
              })
          )
        )
      } else if (view.filters.length === 1) {
        const [filter] = view.filters
        const field = fields.find((field) => field.id === filter.field)
        if (
          field &&
          !filter.group &&
          !filter._?.loading &&
          this.$hasPermission(
            'database.table.view.filter.delete',
            filter,
            workspaceId
          )
        ) {
          examples.push(
            undoableViewSuggestion(
              $t('fieldSuggestions.removeFilter', { field: field.name }),
              $t('viewEditor.filterRemoved', { field: field.name }),
              (undoRedoActionGroupId) =>
                $store.dispatch('view/deleteFilter', {
                  view,
                  filter,
                  undoRedoActionGroupId,
                })
            )
          )
        }
      }
      return examples.slice(0, 3)
    },
    canCopyConfiguration() {
      return (
        !this.readOnly &&
        !this.isPublicView &&
        this.$hasPermission(
          'database.table.view.update',
          this.view,
          this.database.workspace.id
        ) &&
        getCompatibleSourceViews(
          this.$registry,
          this.$store.getters['view/getAll'],
          this.view,
          this.database.workspace.id
        ).length > 0
      )
    },
    filterContextComponent() {
      if (!this.view.ownership_type || !this.database) return null
      const ownershipType = this.$registry.get(
        'viewOwnershipType',
        this.view.ownership_type
      )
      return ownershipType.getFilterContextComponent(this.view, this.database)
    },
  },
  created() {
    this.pickSuggestion = createSampler()
  },
  methods: {
    sortableUid: ulid,
    describeChanges({ filter_changes: changes }) {
      if (!changes) return ''
      const { added, updated, removed, operator } = changes
      return [
        added && this.$t('viewEditor.filtersAdded', { count: added }, added),
        updated &&
          this.$t('viewEditor.filtersUpdated', { count: updated }, updated),
        removed &&
          this.$t('viewEditor.filtersRemoved', { count: removed }, removed),
        operator && this.$t('viewEditor.operatorChanged', { operator }),
      ]
        .filter(Boolean)
        .join(' ')
    },
    filtersApplied(result) {
      this.highlightedFilterIds = result.changed_filter_ids || []
      this.$emit('changed')
    },
    async addFilter({ filterGroupId = null, parentGroupId = null } = {}) {
      try {
        const field = this.getFirstCompatibleField(this.fields)
        if (field === undefined) {
          await this.$store.dispatch('toast/error', {
            title: this.$t(
              'viewFilterContext.noCompatibleFilterTypesErrorTitle'
            ),
            message: this.$t(
              'viewFilterContext.noCompatibleFilterTypesErrorMessage'
            ),
          })
        } else {
          await this.$store.dispatch('view/createFilter', {
            field,
            view: this.view,
            values: {
              field: field.id,
            },
            emitEvent: false,
            readOnly: this.readOnly,
            filterGroupId,
            parentGroupId,
          })
          this.$emit('changed')
        }
      } catch (error) {
        notifyIf(error, 'view')
      }
    },
    getFirstCompatibleField(fields) {
      return fields
        .slice()
        .sort((a, b) => b.primary - a.primary)
        .find((field) => hasCompatibleFilterTypes(field, this.filterTypes))
    },
    async deleteFilter(filter) {
      try {
        await this.$store.dispatch('view/deleteFilter', {
          view: this.view,
          filter,
          readOnly: this.readOnly,
        })
        this.$emit('changed')
      } catch (error) {
        notifyIf(error, 'view')
      }
    },
    async deleteFilterGroup({ group }) {
      try {
        await this.$store.dispatch('view/deleteFilterGroup', {
          view: this.view,
          filterGroup: group,
          readOnly: this.readOnly,
        })
        this.$emit('changed')
      } catch (error) {
        notifyIf(error, 'view')
      }
    },
    /**
     * Updates a filter with the given values. Some data manipulation will also be done
     * because some filter types are not compatible with certain field types.
     */
    async updateFilter({ filter, values }) {
      try {
        await this.$store.dispatch('view/updateFilter', {
          filter,
          values,
          readOnly: this.readOnly,
        })
        this.$emit('changed')
      } catch (error) {
        notifyIf(error, 'view')
      }
    },
    /**
     * Updates the view filter type. It will mark the view as loading because that
     * will also trigger the loading state of the second filter.
     */
    async updateView(view, values) {
      this.$store.dispatch('view/setItemLoading', { view, value: true })

      try {
        await this.$store.dispatch('view/update', {
          view,
          values,
          readOnly: this.readOnly,
        })
        this.$emit('changed')
      } catch (error) {
        notifyIf(error, 'view')
      }

      this.$store.dispatch('view/setItemLoading', { view, value: false })
    },
    async updateFilterType(view, { filterGroup, value }) {
      if (filterGroup === undefined) {
        return await this.updateView(view, { filter_type: value })
      }

      this.$store.dispatch('view/setItemLoading', { view, value: true })
      try {
        await this.$store.dispatch('view/updateFilterGroup', {
          filterGroup,
          values: { filter_type: value },
          readOnly: this.readOnly,
        })
        this.$emit('changed')
      } catch (error) {
        notifyIf(error, 'view')
      }
      this.$store.dispatch('view/setItemLoading', { view, value: false })
    },
  },
}
</script>
