<template>
  <nuxt-link
    class="notification-panel__notification-link"
    :to="url"
    @click="markAsReadAndHandleClick"
  >
    <div class="notification-panel__notification-content-title">
      <i18n-t scope="global" :keypath="titleKey" tag="span">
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
    <RichTextEditor
      :editable="false"
      :mentionable-users="
        $store.getters['workspace/getCollaborators'](workspace.id)
      "
      :model-value="notification.data.message"
    />
  </nuxt-link>
</template>

<script>
import notificationContent from '@baserow/modules/core/mixins/notificationContent'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor.vue'

// A mention in a comment, or a reply in a thread someone took part in.
export default {
  name: 'DocsCommentNotification',
  components: { RichTextEditor },
  mixins: [notificationContent],
  props: {
    notification: {
      type: Object,
      required: true,
    },
  },
  emits: ['close-panel'],
  computed: {
    titleKey() {
      return this.notification.type === 'docs_comment_mention'
        ? 'docsCommentNotification.mention'
        : 'docsCommentNotification.reply'
    },
    url() {
      return this.$registry
        .get('notification', this.notification.type)
        .getRoute(this.notification.data)
    },
  },
  methods: {
    handleClick() {
      this.$emit('close-panel')
    },
  },
}
</script>
