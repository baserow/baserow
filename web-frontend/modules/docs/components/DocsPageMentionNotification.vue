<template>
  <nuxt-link
    class="notification-panel__notification-link"
    :to="url"
    @click="markAsReadAndHandleClick"
  >
    <div class="notification-panel__notification-content-title">
      <i18n-t
        scope="global"
        keypath="docsPageMentionNotification.title"
        tag="span"
      >
        <template #sender>
          <strong v-if="sender">{{ sender }}</strong>
          <strong v-else
            ><s>{{ $t('docsPageMentionNotification.deletedUser') }}</s></strong
          >
        </template>
        <template #pageTitle>
          <strong>{{
            notification.data.page_title || $t('docsPageEditor.untitled')
          }}</strong>
        </template>
        <template #docsName>
          <strong>{{ notification.data.docs_name }}</strong>
        </template>
      </i18n-t>
    </div>
  </nuxt-link>
</template>

<script>
import notificationContent from '@baserow/modules/core/mixins/notificationContent'

export default {
  name: 'DocsPageMentionNotification',
  mixins: [notificationContent],
  props: {
    notification: {
      type: Object,
      required: true,
    },
  },
  emits: ['close-panel'],
  computed: {
    url() {
      return {
        name: 'docs-page',
        params: {
          docsId: this.notification.data.docs_id,
          pageId: this.notification.data.page_id,
        },
      }
    },
  },
  methods: {
    handleClick() {
      this.$emit('close-panel')
    },
  },
}
</script>
