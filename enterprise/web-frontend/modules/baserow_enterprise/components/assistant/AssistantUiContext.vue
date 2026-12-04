<template>
  <div class="assistant__context-badge">
    <i v-if="contextIcon" :class="['assistant__context-icon', contextIcon]"></i>
    <span class="assistant__context-text">{{ label || contextDisplay }}</span>
  </div>
</template>

<script>
export default {
  name: 'AssistantUiContext',
  props: {
    label: { type: String, default: '' },
    uiContext: {
      type: Object,
      default: () => ({}),
    },
  },
  computed: {
    contextIcon() {
      const applicationType = this.uiContext.applicationType
      if (!applicationType) {
        return null
      }

      return this.$registry.get('application', applicationType).getIconClass()
    },
    contextDisplay() {
      if (this.uiContext.service_filter) {
        const { name, id } = this.uiContext.service_filter
        return this.$t('kumaInlinePrompt.filterContext', {
          name: name || '#' + id,
        })
      }
      if (this.uiContext.view) {
        return this.uiContext.table.name + ' - ' + this.uiContext.view.name
      } else if (this.uiContext.table) {
        return this.uiContext.table.name
      } else if (this.uiContext.workflow) {
        return this.uiContext.workflow.name
      } else if (this.uiContext.page) {
        return this.uiContext.page.name
      } else if (this.uiContext.dashboard) {
        return this.uiContext.dashboard.name
      } else if (this.uiContext.agent) {
        return this.uiContext.agent.name
      } else if (this.uiContext.application) {
        return this.uiContext.application.name
      } else if (this.uiContext.workspace) {
        return this.uiContext.workspace.name
      }
      return ''
    },
  },
}
</script>
