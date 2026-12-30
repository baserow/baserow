<template>
  <div class="data-source-item__wrapper">
    <div class="data-source-item">
      <div class="data-source-item__handle" data-sortable-handle />
      <Presentation
        class="flex-grow-1"
        :title="dataSource.name"
        size="medium"
        :image="!isInError ? image : null"
        :icon="isInError ? 'iconoir-warning-circle' : icon"
        :initials="image || icon ? null : '?'"
        :subtitle="subtitle"
        :rounded-icon="false"
        :avatar-color="isInError ? 'red' : 'neutral'"
        @click="
          $hasPermission(
            'builder.page.data_source.update',
            dataSource,
            workspace.id
          ) && $emit('edit', dataSource)
        "
      />
      <i
        v-if="warningMessage"
        v-tooltip:[warningTooltipOptions]="warningMessage"
        class="data-source-item__warning iconoir-warning-triangle"
      ></i>
      <div
        v-if="
          $hasPermission(
            'builder.page.data_source.update',
            dataSource,
            workspace.id
          )
        "
        class="data-source-item__actions"
      >
        <ButtonIcon
          :aria-label="$t('action.edit')"
          icon="iconoir-edit"
          @click="$emit('edit', dataSource)"
        />
        <ButtonIcon
          ref="contextOpener"
          :aria-label="$t('action.moreActionsFor', { name: dataSource.name })"
          type="secondary"
          icon="iconoir-more-vert"
          @click="
            $refs.dataSourceItemContext.toggle(
              $refs.contextOpener.$el,
              'bottom',
              'right',
              4
            )
          "
        />
      </div>
      <DataSourceItemContext
        ref="dataSourceItemContext"
        :shared="shared"
        @delete="$emit('delete', dataSource)"
        @share="$emit('share', dataSource)"
      />
    </div>
  </div>
</template>

<script>
import DataSourceItemContext from '@baserow/modules/builder/components/dataSource/DataSourceItemContext'

export default {
  name: 'DataSourceItem',
  components: { DataSourceItemContext },
  inject: ['workspace', 'builder'],
  props: {
    dataSource: {
      type: Object,
      required: true,
    },
    shared: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  emits: ['delete', 'edit', 'share'],
  data() {
    return {
      // A sentence, so it wraps instead of running out of the list.
      warningTooltipOptions: { contentClasses: 'tooltip__content--expandable' },
    }
  },
  computed: {
    errorMessage() {
      return this.dataSourceType?.getErrorMessage({
        service: this.dataSource,
        application: this.builder,
        workspace: this.workspace,
      })
    },
    isInError() {
      return Boolean(this.errorMessage)
    },
    warningMessage() {
      return this.dataSourceType?.getWarningMessage({
        service: this.dataSource,
        application: this.builder,
        workspace: this.workspace,
      })
    },
    dataSourceType() {
      if (!this.dataSource.type) {
        return null
      }
      return this.$registry.get('service', this.dataSource.type)
    },
    integrationType() {
      return this.dataSourceType?.integrationType
    },
    image() {
      if (
        this.dataSourceType &&
        (!this.integrationType || this.dataSourceType.integrationIsOptional)
      ) {
        // A service without an integration, or for which it's optional, is
        // shown with its own image, or else its icon.
        return this.dataSourceType.image
      }
      return this.integrationType?.image || 'default.png'
    },
    icon() {
      return this.image ? null : this.dataSourceType?.icon
    },
    subtitle() {
      if (this.errorMessage) {
        return this.errorMessage
      }
      return this.dataSourceType
        ? this.dataSourceType.getDescription(this.dataSource, this.builder)
        : this.$t('dataSourceItem.notConfigured')
    },
  },
  methods: {},
}
</script>
